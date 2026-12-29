"""CPU by cause: deltas, processes that end, sessions, and what may leave the plugin. Every process is invented."""

import json

import pytest

from devices_plugin import cpu_times
from devices_plugin.cause_meter import MAX_CAUSE_SESSIONS, CauseMeter
from devices_plugin.causes import CAUSES
from devices_plugin.cpu_times import ProcessTimes, parse_stat
from devices_plugin.probe import Ticks
from devices_plugin.sessions import Process, parse_duration, parse_ps, read_session_memory

CORES = 10
STEP = 10.0


class Machine:
    """A process table that moves: each `sample` is one listing, `STEP` seconds after the last."""

    def __init__(self, panes=None, patterns=None):
        self.now = 1000.0
        self.panes = panes or {}
        self.rows = {}
        self.children = {}
        self.busy_s = 0.0
        self.meter = CauseMeter(patterns, clock=lambda: self.now, times=self._times, ticks=self._ticks)

    def _times(self):
        return {pid: ProcessTimes(None, self.children.get(pid, 0.0)) for pid in self.rows}

    def _ticks(self):
        return Ticks(busy=round(self.busy_s * 100), total=round(self.now * CORES * 100)), CORES

    def run(self, pid, ppid, command, cpu_s=0.0, age_s=5000.0):
        self.rows[pid] = [ppid, command, cpu_s, self.now - age_s]
        return self

    def spend(self, **by_pid):
        for pid, seconds in by_pid.items():
            self.rows[int(pid[1:])][2] += seconds

    def end(self, pid, more_s=0.0, waited=True):
        """`pid` ends after `more_s` more CPU; its parent inherits all it ever used, and its children's."""
        ppid, _command, cpu_s, _start = self.rows.pop(pid)
        if waited:
            self.children[ppid] = self.children.get(ppid, 0.0) + cpu_s + more_s + self.children.pop(pid, 0.0)

    def sample(self, busy=None, step=STEP):
        self.now += step
        self.busy_s += (busy or 0.0) * step
        self.meter.begin()
        self.meter.add(
            {pid: Process(pid, r[0], 1, r[1], None, r[2], max(0.0, self.now - r[3])) for pid, r in self.rows.items()},
            self.panes,
        )
        return self.read()

    def read(self):
        answer = self.meter.snapshot()
        return None if answer is None else {row["cause"]: row["cores"] for row in answer["causes"]}


def used(cores):
    return {cause: value for cause, value in cores.items() if value}


@pytest.fixture
def machine():
    """tmux with one agent in a session, and the operator's own browser."""
    return (
        Machine(panes={200: "fix-login"})
        .run(100, 1, "tmux new-session -d")
        .run(200, 100, "-zsh")
        .run(201, 200, "claude --model opus")
        .run(300, 1, "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    )


def test_two_samples_make_a_number_and_a_lifetime_makes_none(machine):
    machine.rows[300][2] = 90_000.0  # busy for days, idle now
    assert machine.sample() is None
    machine.spend(p201=20.0)
    assert used(machine.sample()) == {"agents": 2.0}


def test_my_browser_and_an_agents_are_two_causes(machine):
    machine.run(210, 201, "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome --remote-debugging-port=1")
    machine.run(211, 210, "/Applications/Google Chrome.app/Contents/Helpers/Google Chrome Helper --type=renderer")
    machine.sample()
    machine.spend(p210=5.0, p211=25.0, p300=10.0)
    assert used(machine.sample()) == {"browsers": 3.0, "apps": 1.0}


def test_a_test_runner_started_by_a_build_tool_is_tests_and_so_is_what_it_starts(machine):
    machine.run(220, 201, "make all").run(221, 220, "/bin/sh -c pytest").run(222, 221, "python -m pytest").run(
        223, 222, "cc -c a.c"
    )
    machine.sample()
    machine.spend(p220=1.0, p222=30.0, p223=9.0)
    assert used(machine.sample()) == {"tests": 3.9, "builds": 0.1}


def test_an_unknown_process_is_other_and_so_is_what_no_process_accounts_for(machine):
    machine.run(400, 1, "/usr/local/sbin/mystery --now")
    machine.sample()
    machine.spend(p400=10.0)
    assert used(machine.sample(busy=3.5)) == {"other": 3.5}
    answer = machine.meter.snapshot()
    assert (answer["busy"], answer["unseen"]) == (3.5, 2.5)
    assert sum(row["cores"] for row in answer["causes"]) == pytest.approx(answer["busy"])


# ── processes that end ─────────────────────────────────────────────────────────────────────────


def test_a_process_born_and_ended_between_samples_is_counted_as_its_parents(machine):
    machine.sample()
    machine.run(230, 201, "git status", age_s=1).end(230, more_s=8.0)
    assert used(machine.sample()) == {"agents": 0.8}


def test_the_last_seconds_of_a_process_keep_its_own_cause_and_are_counted_once(machine):
    machine.run(240, 201, "python -m pytest", cpu_s=100.0)
    machine.sample()
    machine.spend(p240=20.0)
    machine.sample()
    machine.end(240, more_s=15.0)
    assert used(machine.sample()) == {"tests": pytest.approx((20 + 15) / 20, abs=0.01)}


def test_what_an_ended_process_cannot_have_used_is_its_parents(machine):
    machine.run(240, 201, "python -m pytest")
    machine.sample()
    machine.spend(p240=10.0)  # one core
    machine.sample()
    machine.end(240, more_s=5.0)
    machine.run(241, 201, "git gc", age_s=1).end(241, more_s=25.0)
    # 30 s inherited: at one core the run can own 10 of them.
    assert used(machine.sample()) == {"tests": 1.0, "agents": 1.0}


def test_a_whole_branch_that_ends_at_once_is_counted_once(machine):
    machine.run(250, 201, "npm test", cpu_s=1.0).run(251, 250, "node /x/node_modules/.bin/vitest", cpu_s=50.0)
    machine.sample()
    machine.end(251)
    machine.end(250)
    assert used(machine.sample()) == {}


def test_a_child_gone_before_its_time_reached_the_parent_is_not_counted_again(machine):
    machine.run(260, 201, "python -m pytest", cpu_s=500.0)
    machine.sample()
    machine.end(260, waited=False)
    assert used(machine.sample()) == {}
    machine.children[201] = 500.0  # the counter was read a moment too early last time
    assert used(machine.sample()) == {}


def test_an_ended_process_nobody_waited_for_yet_is_not_a_burst_when_somebody_does(machine):
    machine.run(270, 201, "python -m pytest", cpu_s=500.0)
    machine.sample()
    machine.rows[270][1:3] = ["<defunct>", 0.0]
    assert used(machine.sample()) == {}
    machine.children[201] = 500.0
    del machine.rows[270]
    assert used(machine.sample()) == {}


def test_a_new_process_counts_whole_and_a_pid_handed_out_again_is_a_new_process(machine):
    machine.run(280, 201, "python -m pytest", cpu_s=300.0)
    machine.sample()
    machine.end(280)
    machine.run(280, 201, "make all", cpu_s=20.0, age_s=-3)
    machine.run(281, 201, "make all", cpu_s=10.0, age_s=-3)
    assert used(machine.sample())["builds"] == 3.0


def test_an_old_process_missing_from_the_last_listing_is_not_a_burst(machine):
    machine.sample()
    machine.run(290, 1, "/usr/local/sbin/mystery", cpu_s=9000.0)
    assert used(machine.sample()) == {}


# ── sessions ───────────────────────────────────────────────────────────────────────────────────


def sessions_of(machine, cause):
    row = next(row for row in machine.meter.snapshot()["causes"] if row["cause"] == cause)
    return row["sessions"], row["more"]


def test_each_cause_names_the_sessions_it_belongs_to(machine):
    machine.panes[500] = "nightly build"
    machine.run(500, 100, "-zsh").run(501, 500, "python -m pytest").run(210, 201, "python -m pytest")
    machine.sample()
    machine.spend(p501=30.0, p210=10.0, p300=10.0)
    machine.sample()
    assert sessions_of(machine, "tests") == (
        [{"session": "nightly build", "cores": 3.0}, {"session": "fix-login", "cores": 1.0}],
        0,
    )
    assert sessions_of(machine, "apps") == ([], 0)


def test_a_process_that_outlives_its_parent_keeps_its_cause_and_session(machine):
    machine.run(210, 201, "claude helper").run(211, 210, "/opt/tool/worker").run(212, 210, "/opt/google/chrome/chrome")
    machine.sample()
    machine.end(210)
    machine.rows[211][0] = machine.rows[212][0] = 1
    for _ in range(2):
        machine.spend(p211=10.0, p212=20.0)
        machine.sample()
    assert used(machine.read()) == {"agents": 1.0, "browsers": 2.0}
    assert sessions_of(machine, "agents")[0] == [{"session": "fix-login", "cores": 1.0}]


def test_the_cut_is_counted_never_silent(machine):
    count = MAX_CAUSE_SESSIONS + 2
    for i in range(count):
        machine.panes[600 + i] = f"s{i}"
        machine.run(600 + i, 100, "claude")
    machine.sample()
    machine.spend(**{f"p{600 + i}": 10.0 + i for i in range(count)})
    machine.sample()
    named, more = sessions_of(machine, "agents")
    assert len(named) == MAX_CAUSE_SESSIONS and more == 2 and named[0]["session"] == f"s{count - 1}"


# ── the window ─────────────────────────────────────────────────────────────────────────────────


def test_the_readout_is_a_minutes_mean(machine):
    machine.sample()
    machine.spend(p201=60.0)
    assert machine.sample()["agents"] == 6.0
    for expected in (3.0, 2.0, 1.5, 1.2, 1.0, 0.0):
        assert machine.sample()["agents"] == expected
    assert machine.meter.snapshot()["window_s"] == 60.0


def test_a_gap_starts_the_window_again_and_an_old_answer_is_none(machine):
    machine.sample()
    machine.spend(p201=60.0)
    machine.sample()
    machine.now += 50
    assert machine.meter.snapshot() is None
    machine.spend(p201=600.0)
    assert machine.sample() is None
    machine.spend(p201=10.0)
    assert machine.sample()["agents"] == 1.0


def test_a_machine_without_a_meter_still_says_its_causes(machine):
    machine.meter = CauseMeter(clock=lambda: machine.now, times=dict, ticks=lambda: (None, None))
    machine.sample()
    machine.spend(p201=10.0)
    assert used(machine.sample()) == {"agents": 1.0}
    assert (machine.meter.snapshot()["busy"], machine.meter.snapshot()["unseen"]) == (None, None)


def test_parents_that_point_at_each_other_do_not_hang(machine):
    machine.run(10, 11, "a").run(11, 10, "b")
    machine.sample()
    machine.spend(p10=10.0)
    assert used(machine.sample()) == {"other": 1.0}


# ── what may leave the plugin ──────────────────────────────────────────────────────────────────


def test_only_cause_names_numbers_and_session_names_leave(machine):
    secrets = ("sekret", "/Users/me", "https://", "mystery", "opus", "pytest", "Chrome")
    machine.run(210, 201, "python -m pytest --token=sekret /Users/me/repo https://example.test/x")
    machine.run(
        211, 201, "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome --user-data-dir=/tmp/x https://example.test/y"
    )
    machine.run(212, 1, "/Users/me/bin/mystery --api-key=sekret")
    machine.sample()
    machine.spend(p210=10.0, p211=10.0, p212=10.0, p201=10.0)
    machine.sample(busy=5.0)
    answer = machine.meter.snapshot()
    text = json.dumps(answer)
    assert not [word for word in secrets if word in text]
    assert set(answer) == {"window_s", "age_s", "busy", "unseen", "causes"}
    assert {row["cause"] for row in answer["causes"]} == set(CAUSES)
    for row in answer["causes"]:
        assert set(row) == {"cause", "cores", "sessions", "more"}
        for session in row["sessions"]:
            assert set(session) == {"session", "cores"} and session["session"] == "fix-login"


# ── the sources ────────────────────────────────────────────────────────────────────────────────


def test_durations_as_ps_prints_them():
    assert parse_duration("0:01.50") == 1.5
    assert parse_duration("3492:22.54") == 3492 * 60 + 22.54
    assert parse_duration("01:02:03") == 3723
    assert parse_duration("2-01:00:00") == 2 * 86_400 + 3600
    assert parse_duration("-") is None and parse_duration("x-1:00") is None


def test_the_listing_keeps_the_time_and_age_beside_the_command():
    (process,) = parse_ps(
        "10 1 100 2.5 0:03.25 01:40 a b  c\nbroken 1\n11 1 100 2.5 0:03\n", cpu_column=True, time_columns=True
    ).values()
    assert (process.cpu_s, process.age_s, process.command, process.ended) == (3.25, 100, "a b  c", False)


def test_the_meter_reads_the_listing_the_sessions_read_and_starts_nothing(machine):
    ran = []

    def run(argv):
        ran.append(argv[0])
        return "201 1 100 0.0 0:01.00 10:00 claude\n" if argv[0] == "ps" else "s 201\n"

    assert read_session_memory(run, meter=machine.meter)["sessions"][0]["session"] == "s"
    assert ran == ["ps", "tmux"]


def test_linux_counters_are_read_past_a_name_with_brackets():
    line = "42 (a) b) S 1 42 42 0 -1 4194560 10 20 30 40 150 50 300 100 20 0 1 0 9 9 9"
    assert parse_stat(line, 0.01) == ProcessTimes(2.0, 4.0)
    assert parse_stat("42 (a", 0.01) is None


def test_the_linux_table_skips_what_is_not_a_process(tmp_path):
    (tmp_path / "42").mkdir()
    (tmp_path / "42" / "stat").write_text("42 (a) S 1 42 42 0 -1 4194560 10 20 30 40 100 0 0 0 20 0 1 0 9")
    (tmp_path / "43").mkdir()
    (tmp_path / "self").mkdir()
    assert list(cpu_times._read_linux(str(tmp_path))) == [42]


def test_a_machine_with_neither_source_costs_the_short_lived_only(monkeypatch):
    monkeypatch.setattr(cpu_times.platform, "system", lambda: "Plan9")
    assert cpu_times.read_process_times() == {}
    monkeypatch.setattr(cpu_times.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(cpu_times, "_read_mac", lambda: (_ for _ in ()).throw(OSError("no such call")))
    assert cpu_times.read_process_times() == {}


def test_this_machine_says_what_an_ended_child_used():
    import os
    import subprocess
    import sys

    def children():
        return cpu_times.read_process_times()[os.getpid()].children_s

    before = children()
    burn = "import time\nwhile time.process_time() < 0.2: pass"
    subprocess.run([sys.executable, "-c", burn], check=True)
    assert 0.15 < children() - before < 5
