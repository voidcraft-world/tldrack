"""scripts/soak.py: the verdict over invented series, and the readers of a process over invented
text. No rack is started here: `python3 scripts/soak.py --minutes 5` is what starts one, where tmux,
ttyd and the CLI exist. Every number and line below is invented for this file."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import dev_rack  # noqa: E402
import soak  # noqa: E402

WARMUP = 120.0
STEP = 10.0


def series(count: int, step: float = STEP, **columns) -> list[dict[str, float]]:
    """`count` samples `step` seconds apart; each column is a function of (index, seconds)."""
    rows = []
    for i in range(count):
        t = i * step
        row: dict[str, float] = {"t": t}
        for name, value in columns.items():
            row[name.replace("__", ".")] = value(i, t)
        rows.append(row)
    return rows


def per_hour(amount: float):
    """A column that rises `amount` an hour, from 1000."""
    return lambda i, t: 1000.0 + amount * t / 3600.0


def flat(value: float):
    return lambda i, t: value


# -- the verdict ---------------------------------------------------------------


def test_a_flat_series_is_flat():
    rows = series(40, bridge__mem_kb=flat(41_000), bridge__fds=flat(10), rack__snapshot_rows=flat(1))
    assert soak.verdict(rows, WARMUP) == []


def test_a_noisy_flat_series_is_flat():
    # Swings far wider than the tolerance, with no trend: the slope's error is what lets it pass.
    swing = [0, 900, -700, 400, -900, 600, -300, 800, -600, -200]
    mem = lambda i, t: 41_000 + swing[i % len(swing)]  # noqa: E731
    fds = lambda i, t: 10 + (3 if i % 7 == 3 else 0)  # noqa: E731
    rows = series(60, 60.0, bridge__mem_kb=mem, bridge__fds=fds)
    lines = soak.fits(rows, WARMUP)
    assert lines["bridge.mem_kb"].judged
    assert lines["bridge.mem_kb"].stderr > 0
    assert soak.verdict(rows, WARMUP) == []


def test_a_growing_series_is_named_and_the_flat_one_is_not():
    # An hour of samples a minute apart: a window long enough to judge memory.
    noise = [0, 40, -30, 20, -40, 10]
    mem = lambda i, t: 41_000 + 20_000 * t / 3600.0 + noise[i % len(noise)]  # noqa: E731
    rows = series(60, 60.0, bridge__mem_kb=mem, ttyd__mem_kb=flat(18_000), rack__events_refused=flat(0))
    lines = soak.verdict(rows, WARMUP)
    assert len(lines) == 1
    assert lines[0].startswith("bridge.mem_kb grows +")
    assert soak.fits(rows, WARMUP)["bridge.mem_kb"].slope == pytest.approx(20_000, rel=0.01)


def test_memory_over_a_short_window_is_not_judged_and_counts_are():
    # One rising leg of a sawtooth, five minutes long: steep and clean, and not a leak.
    rows = series(
        30,
        bridge__mem_kb=lambda i, t: 40_000 + 15 * t,
        rack__snapshot_rows=lambda i, t: 30 + i % 9,
        bridge__fds=lambda i, t: 10 + i,
    )
    lines = soak.fits(rows, WARMUP)
    assert not lines["bridge.mem_kb"].judged
    assert not lines["rack.snapshot_rows"].judged
    assert not lines["bridge.mem_kb"].grows
    assert lines["bridge.fds"].judged
    assert [line.split()[0] for line in soak.verdict(rows, WARMUP)] == ["bridge.fds"]


def test_a_flat_run_says_which_series_went_unjudged():
    rows = series(30, bridge__mem_kb=flat(41_000), bridge__fds=flat(10), churn__agents=lambda i, t: 5 * i)
    warmup = soak.warmup_end(rows, 5 * 60, 70)
    fits = {name: {**vars(line), "judged": line.judged} for name, line in soak.fits(rows, warmup).items()}
    result = {
        "flat": True,
        "verdict": [],
        "seconds": 300.0,
        "warmup": warmup,
        "churn": {"agents": 145, "readers": 90},
        "fits": fits,
        "samples": rows,
    }
    line = soak.verdict_line(result)
    assert line.startswith("soak: flat (")
    assert "not judged" in line
    assert "bridge.mem_kb" in line
    assert "bridge.fds" not in line


def test_a_count_that_climbs_by_one_a_round_is_named():
    rows = series(40, bridge__threads=lambda i, t: 20 + i, rack__events_refused=lambda i, t: 0)
    assert [line.split()[0] for line in soak.verdict(rows, WARMUP)] == ["bridge.threads"]


def test_rows_that_wander_under_their_ceiling_are_flat():
    # As measured on the bounded bridge: between 31 and 39 rows, moving by up to 8 a sample.
    wander = [35, 33, 33, 35, 35, 36, 35, 36, 36, 39, 38, 39, 38, 38, 36, 33, 35, 35, 33, 31]
    rows = series(40, rack__snapshot_rows=lambda i, t: wander[i % len(wander)])
    assert soak.verdict(rows, WARMUP, {"rack.snapshot_rows": 51}) == []


def test_a_row_past_the_ceiling_is_named_however_short_the_run():
    rows = series(20, rack__snapshot_rows=lambda i, t: min(1 + 5 * i, 80))
    lines = soak.verdict(rows, WARMUP, {"rack.snapshot_rows": 51})
    assert len(lines) == 1
    assert lines[0].startswith("rack.snapshot_rows passes its ceiling of 51 on 9 samples (worst 80")


def test_the_ceiling_is_read_even_when_the_window_is_too_short():
    rows = series(14, rack__snapshot_rows=lambda i, t: 60)  # two samples after the warm-up
    lines = soak.verdict(rows, WARMUP, {"rack.snapshot_rows": 51})
    assert len(lines) == 2
    assert lines[0].startswith("rack.snapshot_rows passes its ceiling")
    assert "samples after the" in lines[1]


def test_growth_inside_the_warmup_is_not_counted():
    warmup = 600.0
    mem = lambda i, t: 30_000 + min(t, warmup) * 50  # noqa: E731  climbs 30 MiB, then holds from the warm-up on
    rows = series(60, 60.0, bridge__mem_kb=mem)
    assert soak.verdict(rows, warmup) == []
    assert soak.verdict(rows, 0.0) != []


def test_too_few_samples_after_the_warmup_is_never_flat():
    rows = series(14, bridge__mem_kb=flat(41_000))  # 130 s: two samples after a 120 s warm-up
    lines = soak.verdict(rows, WARMUP)
    assert len(lines) == 1
    assert "samples after the" in lines[0]


def test_a_restart_is_named():
    pid = lambda i, t: 501 if i < 20 else 777  # noqa: E731
    rows = series(40, bridge__pid=pid, bridge__mem_kb=flat(41_000))
    assert soak.verdict(rows, WARMUP) == ["bridge restarted 1× (pid 501 → 777)"]


def test_a_series_kind_without_a_tolerance_is_not_judged():
    rows = series(40, bridge__mystery=lambda i, t: i * 1000.0)
    assert soak.verdict(rows, WARMUP) == []


def test_the_tolerance_is_absolute_or_a_share_of_the_median():
    assert soak.tolerance_for("bridge.mem_kb", 10_000) == 2048.0
    assert soak.tolerance_for("bridge.mem_kb", 1_000_000) == pytest.approx(20_000.0)
    assert soak.tolerance_for("tmux.fds", 1_000_000) == 2.0


def test_fit_line_reads_an_exact_line():
    slope, stderr = soak.fit_line([0.0, 1.0, 2.0, 3.0], [5.0, 7.0, 9.0, 11.0])
    assert slope == pytest.approx(2.0)
    assert stderr == pytest.approx(0.0)


def test_the_warmup_ends_when_enough_agents_have_ended():
    # Five agents a sample: 70 ended by the sample at index 14, well after a minute.
    rows = series(40, churn__agents=lambda i, t: 5 * i)
    assert soak.warmup_end(rows, 5 * 60, 70) == 14 * STEP


def test_the_warmup_never_ends_before_its_time_part():
    rows = series(400, churn__agents=lambda i, t: 1000 * i)
    assert soak.warmup_end(rows, 5 * 60, 70) == soak.MIN_WARMUP
    assert soak.warmup_end(rows, 12 * 3600, 70) == soak.MAX_WARMUP


def test_a_run_that_never_ended_enough_agents_is_never_flat():
    rows = series(40, churn__agents=lambda i, t: 1, bridge__mem_kb=flat(41_000))
    warmup = soak.warmup_end(rows, 5 * 60, 70)
    lines = soak.verdict(rows, warmup)
    assert len(lines) == 1
    assert "warm-up never ended" in lines[0]


def test_the_warmup_and_the_ceiling_read_the_bridge_bound(tmp_path):
    main_py = tmp_path / "main.py"
    main_py.write_text("import os\n\n#: an invented comment\nENDED_ROWS_MAX = 37\nOTHER = 5\n")
    assert soak.warmup_agents(main_py) == 37 + soak.WARMUP_MARGIN
    assert soak.row_ceiling(main_py) == 37 + soak.LIVE_BETWEEN_ROUNDS
    main_py.write_text("ENDED_ROWS_MAX: int = 8  # typed, with a note\n")
    assert soak.warmup_agents(main_py) == 8 + soak.WARMUP_MARGIN


def test_a_bridge_without_the_bound_is_refused(tmp_path):
    main_py = tmp_path / "main.py"
    main_py.write_text("    ENDED_ROWS_MAX = 50  # indented: a local, not the module's constant\n")
    with pytest.raises(soak.SoakError, match="no ENDED_ROWS_MAX"):
        soak.warmup_agents(main_py)
    with pytest.raises(soak.SoakError):
        soak.warmup_agents(tmp_path / "absent.py")


def test_the_agent_count_is_not_a_judged_series():
    rows = series(40, churn__agents=lambda i, t: 5 * i)
    assert "churn.agents" not in soak.fits(rows, WARMUP)


# -- reading a process ---------------------------------------------------------------

PROC_STATUS = """Name:\tpython3
State:\tS (sleeping)
Pid:\t4242
VmPeak:\t  512000 kB
VmRSS:\t   41234 kB
RssAnon:\t   30000 kB
Threads:\t23
SigQ:\t0/63000
"""

PS_THREADS = """USER       PID   TT   %CPU STAT     STIME     UTIME COMMAND
someone   4242 s001    0.0 S      0:00.08   0:00.28 python3 -m an_invented_server
          4242         0.0 S      0:00.00   0:00.00
          4242         0.1 S      0:00.01   0:00.02

"""

LSOF = "p4242\nfcwd\nftxt\nftxt\nf0\nf1\nf2\nf3\nf12\nfmem\n"

FOOTPRINT = """======================================================================
python3 [4242]: 64-bit    Footprint: 41000000 B (16384 bytes per page)
======================================================================

Auxiliary data:
    phys_footprint: 42205184 B
    phys_footprint_peak: 43000000 B
"""


def test_proc_status_gives_memory_and_threads():
    assert soak.parse_proc_status(PROC_STATUS) == {"mem_kb": 41234, "threads": 23}


def test_proc_status_without_a_field_is_refused():
    with pytest.raises(soak.SoakError):
        soak.parse_proc_status("Name:\tpython3\nVmRSS:\t 1 kB\n")


def test_ps_counts_one_line_per_thread_under_its_header():
    assert soak.count_ps_threads(PS_THREADS) == 3


def test_ps_without_its_header_is_refused():
    with pytest.raises(soak.SoakError):
        soak.count_ps_threads("          4242         0.0 S      0:00.00   0:00.00\n")


def test_lsof_counts_only_numbered_descriptors():
    assert soak.count_lsof_fds(LSOF) == 5


def test_footprint_reads_phys_footprint_in_kib():
    assert soak.parse_footprint(FOOTPRINT) == 42205184 // 1024


def test_footprint_in_another_unit_is_refused():
    with pytest.raises(soak.SoakError):
        soak.parse_footprint("    phys_footprint: 40 MB\n")


def test_at_rest_keeps_the_smaller_count_and_the_latest_memory():
    first = {"mem_kb": 41_000, "fds": 15, "threads": 23}
    second = {"mem_kb": 41_200, "fds": 10, "threads": 24}
    assert soak.at_rest(first, second) == {"mem_kb": 41_200, "fds": 10, "threads": 23}


# -- the rack's own counts, and refusals that start nothing -----------------------------


def test_rack_counts_reads_rows_and_bytes():
    assert soak.rack_counts({"sessions": [{"session": "a"}, {"session": "b"}]}, 900) == {
        "snapshot_rows": 2,
        "snapshot_bytes": 900,
    }
    assert soak.rack_counts({}, 10)["snapshot_rows"] == 0


def test_churn_refuses_readers_that_would_reach_the_stream_cap():
    rack = dev_rack.Rack(root="/nonexistent", port=1, status_port=2)
    with pytest.raises(soak.SoakError, match="cap"):
        soak.churn(rack, 12.0, seconds=1.0, period=1.0, readers=15)


def test_main_refuses_the_live_ports_before_anything(capsys, monkeypatch):
    def never(*args, **kwargs):
        raise AssertionError("a refused run must not wait on, look at or start a rack")

    monkeypatch.setattr(soak.speed, "sealed_rack", never)
    monkeypatch.setattr(soak.speed, "wait_for_free_ports", never)
    for flags in (["--port", "7681"], ["--status-port", "7682"]):
        assert soak.main(["--minutes", "1", *flags]) == 1
        assert "live rack" in capsys.readouterr().out


def test_main_refuses_a_nonpositive_length():
    with pytest.raises(SystemExit):
        soak.main(["--minutes", "0"])
