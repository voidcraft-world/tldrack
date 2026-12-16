"""scripts/soak.py: the verdict over invented series, and the readers of a process over invented
text. No rack is started here: `python3 scripts/soak.py --minutes 5` is what starts one, where tmux,
ttyd and the CLI exist. Every number and line below is invented for this file."""

from __future__ import annotations

import contextlib
import http.client
import json
import math
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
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
    # Threads, not memory: memory's window has its own floor past any warm-up (the settling tests below).
    warmup = 600.0
    threads = lambda i, t: 20 + min(t, warmup) / 60  # noqa: E731  climbs 10 threads, then holds from the warm-up on
    rows = series(60, 60.0, bridge__threads=threads)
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


# -- memory that is still settling (module docstring § MEMORY SETTLES LATER) ---------------------
#
# Measured, not invented: the bridge's resident size on one Linux host, as (seconds into the run, KiB),
# each run with the warm-up it recorded. Two 30-minute runs of a healthy tree, a 1-hour run of the same
# tree, and a 2-hour run of a tree with a real leak.

SETTLING_A = (1800.0, 360.0, (
    (1, 47144), (11, 55256), (71, 58492), (131, 60952), (192, 61780), (252, 62016), (310, 62120), (369, 62288),
    (430, 62372), (492, 62568), (552, 62768), (612, 62912), (672, 62964), (732, 62980), (792, 63444), (851, 63520),
    (913, 63592), (974, 63892), (1033, 63948), (1093, 63956), (1151, 63956), (1212, 64048), (1272, 64080),
    (1333, 64084), (1393, 64108), (1453, 64108), (1512, 64108), (1573, 64380), (1632, 64392), (1692, 64392),
    (1751, 64460),
))  # fmt: skip
SETTLING_B = (1800.0, 360.0, (
    (1, 41360), (11, 50324), (72, 53160), (130, 55376), (191, 56144), (252, 56644), (311, 56924), (371, 57096),
    (432, 57168), (490, 57292), (550, 57912), (608, 58076), (670, 58188), (730, 58268), (792, 58284), (851, 58288),
    (911, 58468), (972, 58468), (1033, 58700), (1092, 58804), (1152, 58876), (1212, 58972), (1272, 59036),
    (1332, 59036), (1392, 59076), (1451, 59076), (1511, 59076), (1571, 59080), (1632, 59084), (1692, 59084),
    (1752, 59084),
))  # fmt: skip
SETTLED_HOUR = (3600.0, 720.0, (
    (0, 47248), (11, 55268), (71, 58496), (133, 60804), (192, 61824), (251, 62200), (312, 62576), (372, 63008),
    (432, 63144), (491, 63376), (552, 64108), (612, 64288), (671, 64332), (732, 64400), (792, 64408), (851, 64412),
    (912, 64440), (972, 64472), (1031, 64472), (1092, 64572), (1152, 64572), (1212, 64572), (1272, 64648),
    (1331, 64696), (1392, 64696), (1452, 64696), (1511, 64744), (1572, 64744), (1632, 64776), (1692, 64776),
    (1752, 64784), (1811, 64784), (1872, 64784), (1933, 64788), (1991, 64788), (2053, 64800), (2112, 64804),
    (2173, 64816), (2232, 64816), (2293, 64816), (2351, 64824), (2412, 64824), (2472, 64824), (2533, 64872),
    (2592, 64872), (2652, 64872), (2711, 64872), (2771, 64872), (2832, 64876), (2891, 64876), (2952, 64904),
    (3012, 64904), (3072, 64992), (3131, 65020), (3193, 65064), (3252, 65064), (3312, 65064), (3372, 65068),
    (3429, 65068), (3492, 65068), (3552, 65072),
))  # fmt: skip
LEAKING_TWO_HOURS = (7200.0, 1440.0, (
    (0, 41284), (5, 48116), (66, 50680), (126, 52364), (186, 53304), (246, 53384), (305, 53700), (366, 54032),
    (426, 54068), (486, 54128), (546, 54372), (606, 54508), (666, 54540), (726, 54652), (786, 54680), (849, 55308),
    (910, 55372), (969, 55688), (1029, 55776), (1092, 57348), (1152, 57480), (1212, 57672), (1271, 57704),
    (1332, 57736), (1391, 57936), (1453, 57996), (1507, 58044), (1567, 58068), (1626, 58220), (1686, 58252),
    (1747, 58380), (1806, 58504), (1867, 58620), (1926, 58672), (1987, 58724), (2047, 59020), (2107, 59204),
    (2167, 59280), (2226, 59404), (2287, 59456), (2347, 59612), (2407, 59708), (2467, 59892), (2527, 60072),
    (2587, 60112), (2647, 60184), (2709, 60300), (2770, 60368), (2832, 61500), (2893, 61664), (2954, 61920),
    (3014, 62224), (3075, 62500), (3135, 62540), (3195, 62640), (3255, 63720), (3314, 64016), (3375, 64160),
    (3436, 64264), (3495, 65152), (3556, 65252), (3616, 65504), (3676, 65676), (3735, 66176), (3795, 66236),
    (3855, 66392), (3916, 66508), (3972, 66572), (4037, 67324), (4097, 67392), (4156, 67444), (4216, 67536),
    (4276, 67576), (4336, 67640), (4395, 67672), (4456, 67724), (4516, 67868), (4576, 67984), (4637, 68060),
    (4689, 68076), (4757, 68136), (4816, 69072), (4876, 69104), (4937, 69144), (4998, 69236), (5057, 69368),
    (5116, 69376), (5174, 69412), (5237, 69440), (5297, 69580), (5357, 69596), (5417, 69724), (5477, 69920),
    (5537, 70116), (5597, 70124), (5658, 70132), (5717, 70196), (5778, 70228), (5838, 70444), (5896, 70616),
    (5957, 71428), (6018, 71536), (6079, 71560), (6136, 71956), (6199, 72092), (6258, 72552), (6317, 72724),
    (6379, 73228), (6437, 73256), (6499, 73352), (6559, 73420), (6617, 73516), (6679, 73516), (6738, 73588),
    (6797, 73760), (6859, 74212), (6920, 74292), (6979, 74320), (7039, 74400), (7099, 74452), (7159, 74992),
))  # fmt: skip


def measured(run):
    seconds, warmup, points = run
    rows = [{"t": float(t), "bridge.mem_kb": float(kib), "bridge.fds": 12.0} for t, kib in points]
    return seconds, warmup, rows


def flat_result(seconds: float, warmup: float, rows) -> dict:
    """The JSON `soak.run` would print for these samples, short of the churn's own counts."""
    lines = soak.verdict(rows, warmup)
    fits = {name: {**vars(line), "grows": line.grows} for name, line in soak.fits(rows, warmup).items()}
    churn = {"agents": int(seconds / 2), "readers": int(seconds / 20)}
    return {
        "flat": not lines,
        "verdict": lines,
        "seconds": seconds,
        "warmup": warmup,
        "churn": churn,
        "fits": fits,
        "samples": rows,
    }


@pytest.mark.parametrize("run", [SETTLING_A, SETTLING_B], ids=["first", "second"])
def test_a_half_hour_run_does_not_read_settling_memory_as_a_leak(run):
    seconds, warmup, rows = measured(run)
    # What a straight line from the warm-up on reads: the bend, as a leak of about 5 MiB an hour.
    after = [row for row in rows if row["t"] >= warmup]
    slope, stderr = soak.fit_line([row["t"] / 3600.0 for row in after], [row["bridge.mem_kb"] for row in after])
    assert slope - 2 * stderr > soak.tolerance_for("bridge.mem_kb", 60_000)
    # The verdict: not judged, said so, and never flat on memory without saying so.
    line = soak.fits(rows, warmup)["bridge.mem_kb"]
    assert not line.judged
    assert not line.grows
    assert line.held == soak.TOO_SHORT_FOR_MEMORY
    assert soak.verdict(rows, warmup) == []
    said = soak.verdict_line(flat_result(seconds, warmup, rows))
    assert said.startswith("soak: flat (")
    assert f"not judged: {soak.TOO_SHORT_FOR_MEMORY}: bridge.mem_kb" in said
    assert "bridge.fds" not in said


def test_the_settled_hour_is_judged_and_flat_as_before():
    seconds, warmup, rows = measured(SETTLED_HOUR)
    line = soak.fits(rows, warmup)["bridge.mem_kb"]
    assert line.judged
    assert line.start >= soak.MEMORY_SETTLE
    assert line.slope + 2 * line.stderr < line.tolerance  # flat by its whole error, not just by its slope
    assert soak.verdict(rows, warmup) == []
    assert "not judged" not in soak.verdict_line(flat_result(seconds, warmup, rows))


def test_a_real_leak_still_reads_as_one():
    seconds, warmup, rows = measured(LEAKING_TWO_HOURS)
    line = soak.fits(rows, warmup)["bridge.mem_kb"]
    assert line.judged
    assert line.slope - 2 * line.stderr > 4 * line.tolerance
    lines = soak.verdict(rows, warmup)
    assert len(lines) == 1
    assert lines[0].startswith("bridge.mem_kb grows +")


def test_a_twelve_hour_run_judges_memory_from_where_its_warmup_ends():
    # The settle floor never moves a long run's window: its warm-up already reaches it.
    assert soak.MEMORY_SETTLE <= soak.MAX_WARMUP
    rows = series(720, 60.0, bridge__mem_kb=per_hour(3000.0), churn__agents=lambda i, t: 30 * i)
    warmup = soak.warmup_end(rows, 12 * 3600, 70)
    line = soak.fits(rows, warmup)["bridge.mem_kb"]
    assert line.start == warmup == soak.MAX_WARMUP
    assert line.points == sum(1 for row in rows if row["t"] >= warmup)
    assert line.grows


def test_memory_with_too_few_samples_past_the_floor_is_still_named():
    # A run that ends right at the floor: one sample past it. The series is never dropped from the fits.
    rows = series(31, 60.0, bridge__mem_kb=per_hour(50_000.0))
    line = soak.fits(rows, 360.0)["bridge.mem_kb"]
    assert not line.judged
    assert line.held == soak.TOO_SHORT_FOR_MEMORY
    assert math.isfinite(line.slope)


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


# -- a churn failure, by kind ---------------------------------------------------------


def test_a_timeout_and_a_refused_connection_are_told_apart():
    assert soak.failure_kind(TimeoutError("timed out")) == soak.TIMED_OUT
    assert soak.failure_kind(urllib.error.URLError(TimeoutError("timed out"))) == soak.TIMED_OUT
    assert soak.failure_kind(urllib.error.URLError(ConnectionRefusedError(61, "refused"))) == soak.REFUSED
    assert soak.failure_kind(ConnectionResetError(54, "reset")) == soak.CLOSED
    assert soak.failure_kind(http.client.RemoteDisconnected("closed")) == soak.CLOSED
    assert soak.failure_kind(http.client.IncompleteRead(b"half")) == soak.CLOSED
    assert soak.failure_kind(ValueError("an invented oddity")) == "raised ValueError"


def test_call_names_the_kind_of_a_request_that_got_no_answer(monkeypatch):
    rack = dev_rack.Rack(root="/nonexistent", port=1, status_port=2)
    raised: list[BaseException] = [TimeoutError("timed out"), urllib.error.URLError(ConnectionRefusedError(61, "no"))]

    def urlopen(request, timeout):
        raise raised.pop(0)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    first, second = soak.call(rack, "POST", "/spawn", {}), soak.call(rack, "POST", "/spawn", {})
    assert (first.status, first.kind) == (0, soak.TIMED_OUT)
    assert (second.status, second.kind) == (0, soak.REFUSED)
    assert soak.Reply(503, b"").kind == "HTTP 503"


def test_failures_are_counted_by_route_and_kind_with_their_round_and_time():
    tally = soak.Tally()
    tally.round = 7
    for _ in range(3):
        tally.fail("POST /spawn", soak.TIMED_OUT, "spawn soak-7-0")
    tally.fail("POST /spawn", soak.REFUSED, "spawn soak-7-1")
    tally.fail("GET /snapshot", "HTTP 500", "the page's poll")
    report = tally.report()
    assert report["failures"] == 5
    assert report["failures_by"] == {
        "POST /spawn": {soak.TIMED_OUT: 3, soak.REFUSED: 1},
        "GET /snapshot": {"HTTP 500": 1},
    }
    first = report["failures_kept"][0]
    assert (first["route"], first["kind"], first["round"]) == ("POST /spawn", soak.TIMED_OUT, 7)
    assert first["t"] >= 0
    assert soak.failure_summary(report["failures_by"]) == (
        f"POST /spawn: 3 {soak.TIMED_OUT}, 1 {soak.REFUSED}; GET /snapshot: 1 HTTP 500"
    )


def test_failures_past_the_bound_are_counted_not_dropped(monkeypatch):
    monkeypatch.setattr(soak, "FAILURES_KEPT", 3)
    tally = soak.Tally()
    for i in range(140):
        tally.fail("POST /spawn", soak.TIMED_OUT if i % 2 else soak.REFUSED)
    report = tally.report()
    assert report["failures"] == 140
    assert len(report["failures_kept"]) == 3
    assert report["failures_not_kept"] == 137
    assert report["failures_bound"] == 3
    assert report["failures_by"] == {"POST /spawn": {soak.TIMED_OUT: 70, soak.REFUSED: 70}}


def test_a_sample_holds_the_load_and_it_is_not_judged():
    load = soak.host_load(lambda: (3.5, 2.0, 1.0), lambda: 8)
    assert load == {"host.load_1m": 3.5, "host.cpus": 8}
    assert soak.host_load(lambda: (_ for _ in ()).throw(OSError("no load here")), lambda: None) == {}
    rows = series(40, host__load_1m=lambda i, t: float(i), host__cpus=flat(8), bridge__fds=flat(10))
    assert "host.load_1m" not in soak.fits(rows, WARMUP)
    assert soak.verdict(rows, WARMUP) == []


# -- a run that is not flat keeps its evidence; a flat one keeps nothing ---------------------

LOG_TEXT = "an invented bridge line: spawn refused\n"


@pytest.fixture
def stand_in(tmp_path, monkeypatch):
    """`soak.run` on a stand-in rack: no port, no tmux, no bridge. The root holds an invented bridge log
    and goes on a clean stop, as `speed.sealed_rack`'s does; `fail` is what the churn records."""
    root = tmp_path / "root"
    plan: dict = {"fail": []}

    @contextlib.contextmanager
    def sealed_rack(options, say=print):
        (root / "state").mkdir(parents=True)
        (root / "state" / "bridge-7791.log").write_text(LOG_TEXT)
        (root / "tmux").mkdir()
        (root / "tmux" / "not-a-log.sock").write_text("")
        try:
            yield dev_rack.Rack(root=str(root), port=7781, status_port=7791)
        finally:
            shutil.rmtree(root)

    rows = iter(series(40, churn__agents=lambda i, t: 5 * i, bridge__pid=flat(423), bridge__fds=flat(10), tmux__threads=flat(1)))

    def churn(rack, rate, *, seconds, period, readers, between, tally):
        for index in range(40):
            tally.round = index
            between(index)
        for route, kind in plan["fail"]:
            tally.fail(route, kind, "an invented request")
        return tally

    class Page:
        def __init__(self, *args):
            pass

        start = stop = lambda self: None

    monkeypatch.setattr(soak.speed, "sealed_rack", sealed_rack)
    monkeypatch.setattr(soak.speed, "require_own", lambda rack: None)
    monkeypatch.setattr(soak, "call", lambda *args, **kwargs: soak.Reply(201, b""))
    monkeypatch.setattr(soak, "Page", Page)
    monkeypatch.setattr(soak, "churn", churn)
    monkeypatch.setattr(soak, "take_sample", lambda rack, started, tally: next(rows))
    monkeypatch.setattr(soak, "soak_sessions_on_default_server", list)
    plan["keep_under"] = tmp_path / "state" / "soak"
    plan["root"] = root
    return plan


def test_a_run_that_is_not_flat_keeps_the_bridge_log_and_names_where(stand_in, monkeypatch):
    monkeypatch.setattr(soak, "bridge_stacks", lambda *_: pytest.fail("tracing must be opt-in"))
    stand_in["fail"] = [("POST /spawn", soak.TIMED_OUT)] * 2 + [("POST /hook", soak.REFUSED)]
    result = soak.run(300.0, keep_under=stand_in["keep_under"], say=lambda line: None)
    assert not result["flat"]
    assert not stand_in["root"].exists()  # the root went, as on a clean stop
    kept = result["kept"]
    where = stand_in["keep_under"].parent / kept["dir"]
    assert kept["dir"].startswith("soak/")
    assert (where / "rack" / "state" / "bridge-7791.log").read_text() == LOG_TEXT
    assert kept["files"] == ["rack/state/bridge-7791.log"]
    assert not (where / "rack" / "tmux").exists()  # only logs are copied
    saved = json.loads((where / "result.json").read_text())
    assert saved["churn"]["failures"] == 3
    line = soak.verdict_line(result)
    assert f"POST /spawn: 2 {soak.TIMED_OUT}; POST /hook: 1 {soak.REFUSED}" in line
    assert line.endswith(f"the rack's logs are kept in <state>/{kept['dir']}")


def test_a_flat_run_keeps_nothing(stand_in, monkeypatch):
    monkeypatch.setattr(soak, "bridge_stacks", lambda *_: pytest.fail("tracing a flat run"))
    result = soak.run(300.0, stacks=True, keep_under=stand_in["keep_under"], say=lambda line: None)
    assert result["flat"], result["verdict"]
    assert result["kept"] is None
    assert not stand_in["keep_under"].exists()
    assert "kept" not in soak.verdict_line(result)


@pytest.fixture
def trace_target(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(dev_rack, "require_own", lambda rack: None)
    monkeypatch.setattr(dev_rack, "_listener_pid", lambda port: 423)
    return dev_rack.Rack("sealed", 7781, 7791)


def test_stacks_are_local_and_only_function_names_survive(stand_in, trace_target, monkeypatch):
    stand_in["fail"] = [("POST /hook", soak.TIMED_OUT)]

    def trace(argv, **kwargs):
        assert argv == ["pstack", "-s", "-n", "-M", "16", "423"]
        assert kwargs["timeout"] == 5 and kwargs["stderr"] == subprocess.DEVNULL
        return subprocess.CompletedProcess(
            argv,
            0,
            b"lwp: 42, name: private\n#0  0x0 in poll!(private) in /private/lib.so\n"
            b"#1  0xab in Py_Call%() at private.c:31\n#2  0x2 in bad/name()\n#0  0xf in read()\n",
        )

    monkeypatch.setattr(subprocess, "run", trace)
    result = soak.run(300, stacks=True, keep_under=stand_in["keep_under"], say=lambda line: None)
    saved = json.loads((stand_in["keep_under"].parent / result["kept"]["dir"] / "result.json").read_text())
    assert saved["bridge_stacks"] == {"status": "captured", "threads": [["poll", "Py_Call"], ["read"]]}
    assert "bridge_stacks" not in result and not result["flat"]


def test_stacks_flag_skips_a_broken_seal(stand_in, monkeypatch):
    sessions = iter([[], ["soak-leftover"]])
    monkeypatch.setattr(soak, "soak_sessions_on_default_server", lambda: next(sessions))
    monkeypatch.setattr(soak, "state_dir", lambda: stand_in["keep_under"].parent)
    monkeypatch.setattr(soak, "bridge_stacks", lambda *_: pytest.fail("tracing a broken seal"))
    assert soak.main(["--minutes", "5", "--stacks", "--tldrack", "tldrack"]) == 1
    saved = json.loads(next(stand_in["keep_under"].glob("*/result.json")).read_text())
    assert "the seal broke" in saved["verdict"][0] and "bridge_stacks" not in saved


def test_native_frame_bounds():
    stack = b"#0  0x0 in poll()\n" + b"#1  0x1 in read()\n" * 30
    assert soak.native_frames(stack * 100) == [["poll"] + ["read"] * 15] * 32


def test_stacks_refuse_live_missing_replaced_or_foreign_targets(trace_target, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_kw: pytest.fail("unsafe trace"))
    refused = {"status": "unverified"}
    assert soak.bridge_stacks(dev_rack.Rack("live", 7681, 7682), 423) == refused
    assert soak.bridge_stacks(trace_target, None) == refused
    assert soak.bridge_stacks(trace_target, 424) == refused

    def foreign(rack):
        raise dev_rack.RackError("foreign port")

    monkeypatch.setattr(dev_rack, "require_own", foreign)
    assert soak.bridge_stacks(trace_target, 423) == refused
    monkeypatch.setattr(sys, "platform", "darwin")
    assert soak.bridge_stacks(trace_target, 423) == {"status": "unsupported"}


@pytest.mark.parametrize("problem", ["missing", "denied", "timeout"])
def test_unavailable_stacks_do_not_fail_the_run(trace_target, monkeypatch, problem):
    def trace(argv, **kwargs):
        if problem == "missing":
            raise FileNotFoundError
        if problem == "timeout":
            raise subprocess.TimeoutExpired(argv, 5)
        return subprocess.CompletedProcess(argv, 1, b"#0  0x0 in poll()")

    monkeypatch.setattr(subprocess, "run", trace)
    assert soak.bridge_stacks(trace_target, 423) == {"status": "timeout" if problem == "timeout" else "unavailable"}


def test_only_the_newest_kept_runs_stay(tmp_path, monkeypatch):
    monkeypatch.setattr(soak, "KEEP_RUNS", 2)
    root = tmp_path / "root"
    (root / "state").mkdir(parents=True)
    (root / "state" / "bridge-7791.log").write_text(LOG_TEXT)
    under = tmp_path / "state" / "soak"
    under.mkdir(parents=True)
    # Beside the runs, things that are not a kept run's: never removed, and a link never followed.
    (under / "notes").mkdir()
    (under / "20261101T000000Z.txt").write_text("not a run directory")
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "rack").mkdir(parents=True)
    (under / "20261001T000000Z").symlink_to(elsewhere, target_is_directory=True)
    for stamp in ("20261203T220000Z", "20261210T220000Z", "20261217T220000Z"):
        soak.keep_evidence(root, under, {"flat": False}, stamp=stamp)
    runs = sorted(path.name for path in under.iterdir() if path.is_dir() and not path.is_symlink())
    assert runs == ["20261210T220000Z", "20261217T220000Z", "notes"]
    assert (under / "20261101T000000Z.txt").exists()
    assert (under / "20261001T000000Z").is_symlink() and (elsewhere / "rack").is_dir()


def test_runs_kept_in_one_second_are_ordered_by_their_suffix(tmp_path, monkeypatch):
    monkeypatch.setattr(soak, "KEEP_RUNS", 2)
    root = tmp_path / "root"
    root.mkdir()
    under = tmp_path / "soak"
    names = [soak.keep_evidence(root, under, {}, stamp="20261203T220000Z")["dir"] for _ in range(11)]
    assert names[1] == "soak/20261203T220000Z-2"
    assert sorted(path.name for path in under.iterdir()) == ["20261203T220000Z-10", "20261203T220000Z-11"]


def test_a_log_past_the_cap_keeps_its_head_and_tail_and_counts_the_middle(tmp_path):
    lines = [f"invented line {i:05d}: a request raised\n".encode() for i in range(2000)]
    source = tmp_path / "bridge-7791.log"
    source.write_bytes(b"".join(lines))
    copy = tmp_path / "copy.log"
    left_out = soak.copy_capped(source, copy, cap=4096)
    kept = copy.read_bytes()
    assert kept.startswith(lines[0] + lines[1])  # the first traceback
    assert kept.endswith(lines[-2] + lines[-1])  # the run's end
    assert left_out > 0
    assert f"soak.py left out {left_out:,} bytes of this log here".encode() in kept
    note = next(line for line in kept.splitlines(keepends=True) if b"left out" in line)
    assert len(kept) - len(note) + left_out == source.stat().st_size  # every byte is kept or counted
    for line in kept.splitlines(keepends=True):
        assert line == note or line in lines  # cut at line ends, never mid-line
    assert len(kept) <= 4096 + len(note)


def test_a_log_under_the_cap_is_copied_byte_for_byte(tmp_path):
    source = tmp_path / "bridge-7791.log"
    source.write_bytes(b"invented \xff bytes\nno newline at the end")
    copy = tmp_path / "copy.log"
    assert soak.copy_capped(source, copy, cap=4096) == 0
    assert copy.read_bytes() == source.read_bytes()


def test_a_kept_run_names_a_log_it_cut(tmp_path, monkeypatch):
    monkeypatch.setattr(soak, "LOG_COPY_MAX", 1024)
    root = tmp_path / "root"
    (root / "state").mkdir(parents=True)
    (root / "state" / "bridge-7791.log").write_bytes(b"an invented line\n" * 500)
    kept = soak.keep_evidence(root, tmp_path / "soak", {}, stamp="20261203T220000Z")
    assert kept["files"] == ["rack/state/bridge-7791.log"]
    assert kept["left_out"]["rack/state/bridge-7791.log"] > 0
