"""rack_load.py: which processes are the rack's, and what they used between two looks."""

import pytest

from tldrack.rack_load import LoadMeter, LoadSampler, Process, by_part, cpu_seconds, load_row, parse_ps
from tldrack.rack_stats import PartLoad

BRIDGE = 100
SERVE = "/x/plugins/laya/runtime/.venv/bin/python serve.py"


def process(pid, ppid, cpu_s=0.0, command="git status", rss=10):
    return Process(pid, ppid, rss, cpu_s, command)


@pytest.mark.parametrize(
    "text,want",
    [("0:00.03", 0.03), ("136:51.20", 8211.2), ("01:02:03", 3723.0), ("2-01:00:00", 176400.0), ("??", None), ("", None)],
)
def test_cpu_seconds_reads_both_systems(text, want):
    assert cpu_seconds(text) == want


def test_parse_ps_keeps_the_command_whole_and_skips_other_lines():
    text = "  100     1  2048   0:01.50 /usr/bin/python3 tldrack --port 1\n  7 100 0 0:00.00\nPID PPID RSS TIME COMMAND\n 8 1 x 0:00.00 a\n"
    assert parse_ps(text) == [
        Process(100, 1, 2048 * 1024, 1.5, "/usr/bin/python3 tldrack --port 1"),
        Process(7, 100, 0, 0.0, ""),
    ]


def test_the_rack_is_the_bridge_and_its_descendants_and_never_an_agent():
    found = by_part(
        [
            process(BRIDGE, 1, command="python tldrack"),
            process(2, BRIDGE, command="/opt/bin/ttyd -i /tmp/ttyd.sock"),
            process(3, 2, command="sh -c attach"),
            process(4, 3, command="tmux attach -t =vc-1"),
            process(5, BRIDGE, command=SERVE),
            process(6, 5, command="python worker"),
            process(7, BRIDGE),
            process(8, 1, command="tmux new-session"),
            process(9, 8, command="claude"),
        ],
        BRIDGE,
    )
    assert {part: sorted(p.pid for p in rows) for part, rows in found.items()} == {
        "bridge": [BRIDGE],
        "terminal": [2, 3, 4],
        "laya": [5, 6],
        "helpers": [7],
    }


def read(meter, at, own, reaped, *children):
    parts = meter.read([process(BRIDGE, 1, rss=1000), *children], BRIDGE, at=at, own_s=own, reaped_s=reaped)
    return None if parts is None else {part.part: round(part.cpu_s, 6) for part in parts}


def test_cpu_is_the_difference_of_two_looks_and_a_child_that_ended_between_them_counts():
    meter = LoadMeter()
    git = process(7, BRIDGE, 2.0)
    assert read(meter, 0, 5.0, 1.0, git, process(5, BRIDGE, 30.0, SERVE)) is None, "one look has no interval"
    # git ended after 0.5 s more, and a child nobody saw took 0.25 s: both reached the reaped total.
    got = read(meter, 60, 8.0, 1.0 + 2.5 + 0.25, process(5, BRIDGE, 33.0, SERVE))
    assert got == {"bridge": 3.0, "terminal": 0.0, "laya": 3.0, "helpers": 0.75}
    # Laya stopped: all of its time is reaped at once, and none of it is new.
    assert read(meter, 120, 8.0, 3.75 + 33.0) == {"bridge": 0.0, "terminal": 0.0, "laya": 0.0, "helpers": 0.0}


def test_a_reused_pid_is_another_process():
    meter = LoadMeter()
    ttyd = process(2, BRIDGE, 1.0, "ttyd")
    read(meter, 0, 0, 0, ttyd, process(3, 2, 50.0, "tmux attach"))
    assert read(meter, 60, 0, 0, ttyd, process(3, 2, 0.5, "tmux attach"))["terminal"] == 0.5


def test_the_sampler_reports_from_its_second_look_and_forgets_while_off():
    on, reported = [True], []
    sampler = LoadSampler(reported.append, enabled=lambda: on[0], processes=list)
    sampler.tick()
    assert sampler.latest() is None and reported == []
    sampler.tick()
    assert [part.part for part in reported[0]] == ["bridge", "terminal", "laya", "helpers"]
    assert sampler.latest()[1] == reported[0]
    on[0] = False
    sampler.tick()
    assert sampler.latest() is None and len(reported) == 1
    on[0] = True
    sampler.tick()
    assert len(reported) == 1, "the time it was off is no interval"


def test_a_process_table_that_cannot_be_read_is_no_sample():
    sampler = LoadSampler(lambda parts: pytest.fail("nothing was read"), processes=lambda: None)
    sampler.tick()
    sampler.tick()
    assert sampler.latest() is None


def test_a_part_is_percent_of_one_core():
    assert load_row(PartLoad("bridge", cpu_s=90.0, wall_s=60.0, rss_bytes=5, processes=1)) == {
        "part": "bridge",
        "cpu_percent": 150.0,
        "rss_bytes": 5,
        "processes": 1,
    }
