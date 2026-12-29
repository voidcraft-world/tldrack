"""scripts/speed.py: the arithmetic, the baseline's keys and the machine label. Nothing is started
here: a run (`python3 scripts/speed.py --machine <label>`) starts its own sealed racks."""

from __future__ import annotations

import json
import statistics
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import speed
import speed_cases
import speed_fixture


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


# -- a rack, started and stopped ---------------------------------------------------


@pytest.fixture
def racks(monkeypatch):
    """`dev_rack`'s start and stop as stand-ins that keep what they were asked for."""
    seen = SimpleNamespace(started=[], stopped=[], roots=[], left=[])

    def start(root, port, status_port, **more):
        seen.started.append(more)
        return speed.dev_rack.Rack(str(root), port, status_port)

    real_root = speed.dev_rack._short_root
    monkeypatch.setattr(speed.dev_rack, "_short_root", lambda prefix: seen.roots.append(real_root(prefix)) or seen.roots[-1])
    monkeypatch.setattr(speed.dev_rack, "start", start)
    monkeypatch.setattr(speed.dev_rack, "stop", lambda rack, **_: seen.stopped.append(rack.root) or list(seen.left))
    monkeypatch.setattr(speed.dev_rack, "require_own", lambda rack: None)
    monkeypatch.setattr(speed.dev_rack, "ports_held", lambda *ports: [])
    yield seen
    for root in seen.roots:
        speed.shutil.rmtree(root, ignore_errors=True)


def quiet(_line: str) -> None:
    pass


def test_a_rack_is_stopped_once_and_its_root_goes_each_time(racks):
    for _ in range(3):
        with speed.sealed_rack(speed.RackOptions(tldrack=["x"]), say=quiet) as rack:
            assert Path(rack.root).is_dir()
    assert racks.stopped == [str(root) for root in racks.roots] and len(set(racks.stopped)) == 3
    assert not any(root.exists() for root in racks.roots)
    assert all(more["seal"] == speed.dev_rack.Seal() for more in racks.started)  # the default measures' seal is the old one


def test_a_root_that_a_closing_shell_still_writes_in_goes_too_and_one_that_stays_is_said(tmp_path, monkeypatch):
    root, real, said = tmp_path / "root", speed.shutil.rmtree, []
    root.mkdir()
    late = iter([True])

    def rmtree(path, **more):
        real(path, **more)
        if next(late, False):
            (root / "zsh").mkdir(parents=True)

    monkeypatch.setattr(speed.shutil, "rmtree", rmtree)
    speed.remove_root(root, say=said.append)
    assert not root.exists() and said == []
    root.mkdir()
    monkeypatch.setattr(speed.shutil, "rmtree", lambda path, **more: None)
    speed.remove_root(root, say=said.append, seconds=0)
    assert said == [f"speed: the rack's root could not be removed: {root}"]


def test_what_a_caller_prepares_is_made_before_the_start_and_shapes_its_seal(racks):
    def prepare(root):
        assert racks.started == []
        (root / "repo").mkdir()
        return speed.dev_rack.Seal(start_dir=root / "repo", isolated=True)

    with speed.sealed_rack(speed.RackOptions(tldrack=["x"], prepare=prepare), say=quiet):
        pass
    assert racks.started[0]["seal"].isolated and racks.started[0]["seal"].start_dir.name == "repo"


def test_a_port_taken_while_the_rack_was_prepared_is_waited_out_before_the_start(racks, monkeypatch):
    seen = []
    monkeypatch.setattr(speed, "wait_for_free_ports", lambda options, *, say: seen.append("looked"))

    def prepare(root):
        seen.append("prepared")
        return speed.dev_rack.Seal()

    with speed.sealed_rack(speed.RackOptions(["x"], prepare=prepare), say=quiet):
        assert seen == ["looked", "prepared", "looked"]


def test_a_setup_that_fails_starts_nothing_stops_nothing_and_keeps_its_root(racks):
    said = []

    def prepare(root):
        raise speed.SpeedError("no tree could be made")

    with (
        pytest.raises(speed.SpeedError, match="no tree"),
        speed.sealed_rack(speed.RackOptions(["x"], prepare=prepare), say=said.append),
    ):
        pytest.fail("the body ran")
    assert racks.started == racks.stopped == [] and racks.roots[0].is_dir()
    assert any("root is kept" in line for line in said)


def test_a_run_that_fails_still_stops_its_rack(racks):
    with pytest.raises(RuntimeError, match="mid-run"), speed.sealed_rack(speed.RackOptions(["x"]), say=quiet):
        raise RuntimeError("mid-run")
    assert racks.stopped == [str(racks.roots[0])] and racks.roots[0].is_dir()


def test_a_rack_that_does_not_stop_fails_a_run_that_was_whole(racks):
    racks.left = [":7791 still answers"]
    with pytest.raises(speed.SpeedError, match="did not stop: :7791"), speed.sealed_rack(speed.RackOptions(["x"]), say=quiet):
        pass


def test_a_bridge_that_is_not_its_own_is_never_timed(racks, monkeypatch):
    def another(_rack):
        raise speed.dev_rack.RackError("another rack holds the dev ports")

    monkeypatch.setattr(speed.dev_rack, "require_own", another)
    refused = pytest.raises(speed.SpeedError, match="another rack holds the dev ports: nothing was timed")
    with refused, speed.sealed_rack(speed.RackOptions(["x"]), say=quiet):
        pytest.fail("the body ran")
    assert racks.stopped == [str(racks.roots[0])]  # what it started; `stop` leaves the other alone


@pytest.mark.parametrize("ports", [(7681, 7791), (7781, 7682), (7781, 7781)])
def test_the_live_ports_are_refused_before_anything_is_made(racks, ports):
    options = speed.RackOptions(["x"], *ports, prepare=lambda root: pytest.fail("prepared"))
    with pytest.raises(speed.SpeedError, match="the sealed rack"), speed.sealed_rack(options, say=quiet):
        pytest.fail("the body ran")
    assert racks.roots == []


# -- a case's runs -----------------------------------------------------------------


COUNTS = {"rows": 50, "trees": 250, "plans": 40, "leads": 1}
PRODUCT = speed_fixture.Product("/venv/python", Path("/page"), "a" * 40, "p", {"git": "2"})


class Busy:
    """A busy rack that is not there: it is this run's own as often as `own` says."""

    def __init__(self, own=lambda: True):
        self.counts, self.digest, self.rack, self.own = dict(COUNTS), "f", None, own

    def require_own(self):
        if not self.own():
            raise speed.SpeedError("another rack holds the dev ports: nothing was timed")


def case_of(run) -> speed_cases.Case:
    return speed_cases.Case("fixture", run, (speed_cases.Metric("open", ""),), must_be_zero=("stale",))


def good(trial) -> None:
    trial.observe("open", 1.0)
    trial.count("stale", 0)


@pytest.fixture
def busy(monkeypatch):
    """What `busy_rack` hands over: the next of `racks`, else a good one, with a watch that found `foreign`."""
    given = SimpleNamespace(racks=[], foreign=[], held=[])

    @contextmanager
    def busy_rack(product, options, spec=None, *, say):
        watch = SimpleNamespace(held_open=lambda rack: given.held, foreign=lambda: given.foreign, unread=0)
        yield (given.racks.pop(0) if given.racks else Busy()), watch

    monkeypatch.setattr(speed_fixture, "busy_rack", busy_rack)
    return given


def run(case, tmp_path, runs=1) -> speed_cases.Block:
    options, store = speed.RackOptions(["x"]), speed_cases.Store(tmp_path)
    return speed.run_case(case, "linux-x86_64-8c", runs, options, PRODUCT, store, quiet)


def test_five_whole_runs_are_five_owned_ones(busy, tmp_path):
    block = run(case_of(good), tmp_path, 5)
    assert block.whole and [trial.run for trial in block.trials] == [1, 2, 3, 4, 5]
    assert speed_cases.fixture_line(block).startswith(
        "fixture: 5 owned runs with 50 rows, 250 trees, 40 plans, 1 open LEAD and 0"
    )


def test_a_run_that_fails_is_kept_as_failed_and_the_next_one_runs(busy, tmp_path):
    once = iter([True])

    def shaky(trial):
        trial.observe("open", 1.0)
        if next(once, False):
            raise speed.SpeedError("no answer")
        trial.count("stale", 0)

    block = run(case_of(shaky), tmp_path, 2)
    assert [trial.failure for trial in block.trials] == ["SpeedError: no answer", None]
    assert block.trials[0].samples == {"open": [1.0]} and block.trials[0].foreign_writes is None and not block.whole


def test_a_rack_lost_during_a_run_owns_none_of_its_numbers(busy, tmp_path):
    asked = iter([True, False])
    busy.racks.append(Busy(own=lambda: next(asked)))
    (trial,) = run(case_of(good), tmp_path).trials
    assert not trial.owned and "another rack" in trial.failure


@pytest.mark.parametrize("where", ["foreign", "held"])
def test_a_foreign_write_fails_a_run_that_was_whole_otherwise(busy, tmp_path, where):
    setattr(busy, where, ["a session on the default tmux server"])
    (trial,) = run(case_of(good), tmp_path).trials
    assert trial.owned and trial.foreign_writes == 1 and trial.failure == "foreign write: a session on the default tmux server"


# -- the command -------------------------------------------------------------------

HERE = ["--machine", "linux-x86_64-8c"]


@pytest.mark.parametrize(
    "argv",
    [
        ["--runs", "5"],
        ["--store", "/x"],
        ["--case", "fixture", "--check"],
        ["--case", "fixture", "--record"],
        ["--case", "fixture", "--runs", "0"],
        ["--case", "nothing"],
    ],
    ids=" ".join,
)
def test_flags_that_do_not_go_together_are_refused(argv, capsys):
    with pytest.raises(SystemExit) as refused:
        speed.main([*HERE, *argv])
    assert refused.value.code == 2 and "error:" in capsys.readouterr().err


@pytest.fixture
def product(monkeypatch):
    @contextmanager
    def built(tldrack, *, say):
        yield PRODUCT

    monkeypatch.setattr(speed_fixture, "built_product", built)


def test_a_case_whose_module_is_not_there_is_said_to_be_missing(monkeypatch, tmp_path, capsys):
    monkeypatch.setitem(speed_cases.REGISTRY, "browser", ("speed_nowhere", "one that comes later"))
    monkeypatch.setattr(speed_fixture, "built_product", lambda *a, **k: pytest.fail("built for nothing"))
    assert speed.main([*HERE, "--case", "browser", "--store", str(tmp_path)]) == 1
    assert capsys.readouterr().out == "browser: MISSING, there is no scripts/speed_nowhere.py yet\n"


def test_all_runs_what_is_there_names_what_is_not_and_fails(busy, product, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(speed_cases, "REGISTRY", {"fixture": ("speed_fixture", ""), "browser": ("speed_nowhere", "")})
    monkeypatch.setattr(speed_fixture, "CASE", case_of(good))
    assert speed.main([*HERE, "--case", "all", "--runs", "2", "--store", str(tmp_path)]) == 1
    said = capsys.readouterr().out
    assert "fixture: 2 owned runs" in said and "browser: MISSING" in said


def test_a_second_block_is_paired_with_the_first_and_compare_pairs_them_again(busy, product, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(speed_fixture, "CASE", case_of(good))
    monkeypatch.setattr(speed_cases, "REGISTRY", {"fixture": ("speed_fixture", "")})
    stamps = iter(["20261201T120000Z", "20261201T130000Z"])
    monkeypatch.setattr(speed_cases, "now_stamp", lambda: next(stamps))
    argv = [*HERE, "--case", "fixture", "--runs", "2", "--store", str(tmp_path)]
    assert speed.main(argv) == 0
    assert "nothing to compare with yet" in capsys.readouterr().out
    assert speed.main(argv) == 0
    assert "fixture: 2 pairs" in capsys.readouterr().out
    assert speed.main([*HERE, "--case", "compare", "--store", str(tmp_path)]) == 0
    assert "A/A, one product" in capsys.readouterr().out


def test_a_block_that_is_not_whole_fails_the_command_and_is_still_kept(busy, product, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(speed_fixture, "CASE", case_of(lambda trial: None))
    assert speed.main([*HERE, "--case", "fixture", "--runs", "1", "--store", str(tmp_path)]) == 1
    assert "run 1 FAILED: open: never observed; stale must be 0 and was not reported" in capsys.readouterr().out
    assert len(list((tmp_path / "fixture").glob("*.json"))) == 1


@pytest.mark.parametrize(
    ("argv", "said"),
    [
        (["--tldrack", "tldrack"], "times this checkout alone"),
        (["--tldrack", "/nowhere/bin/tldrack"], "there is no"),
        (["--status-port", "7682"], "7682"),
        (["--store", str(speed.ROOT / "x")], "never inside the checkout"),
    ],
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_a_case_refuses_what_it_may_not_time_before_a_rack_starts(argv, said, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(speed.dev_rack, "start", lambda *a, **k: pytest.fail("started"))
    assert speed.main([*HERE, "--case", "fixture", "--store", str(tmp_path), *argv]) == 1
    assert said in capsys.readouterr().err
