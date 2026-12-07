"""The vitals check: what a host's one-shot prints and how it reads, and when a check runs, is skipped,
fails and is forgotten, and the history point each one leaves. No test here reaches another machine:
the one-shot is a seam. Every value is invented."""

import shutil
import subprocess
import threading

import pytest

from devices_plugin import vitals as vitals_module
from devices_plugin.disk import DiskReading
from devices_plugin.history import History
from devices_plugin.power import Power, Thermal
from devices_plugin.probe import Reading, Ticks
from devices_plugin.vitals import (
    REMOTE_SCRIPT,
    Vitals,
    VitalsChecker,
    parse_vitals,
    run_one_shot,
    vitals_argv,
)

KIB = 1024

LINUX_OUT = """os=Linux x86_64
cores=8
page_size=4096
cpu=cpu  1000 0 500 8000 500 0 0 0 0 0
mem_total_kb=16000000
mem_avail_kb=12000000
swap_total_kb=4000000
swap_free_kb=3000000
ps.ADP1.type=Mains
ps.ADP1.online=1
ps.BAT0.type=Battery
ps.BAT0.status=Discharging
ps.BAT0.capacity=41
ps.BAT0.current_now=1500000
ps.BAT0.voltage_now=12000000
ps.hid-mouse.type=Battery
ps.hid-mouse.scope=Device
ps.hid-mouse.capacity=90
tz.x86_pkg_temp=88000
tz.BAT0=36500
tz.acpitz=101000
hw.coretemp.temp1_input=91000
hw.coretemp.temp2_input=87000
df=/dev/nvme0n1p2   239313084 221532176   5552164      98% /
"""

MAC_OUT = """os=Darwin arm64
cores=10
mem_total=34359738368
cpu_pct=240.0
swap=total = 2048.00M  used = 1024.50M  free = 1023.50M  (encrypted)
vm:Mach Virtual Memory Statistics: (page size of 16384 bytes)
vm:Pages wired down:                          200000.
vm:Pages purgeable:                            10000.
vm:Anonymous pages:                           900000.
vm:Pages occupied by compressor:              100000.
vm:Swapins:                                         0.
vm:Swapouts:                                        0.
bat.CurrentCapacity=12
bat.MaxCapacity=100
bat.IsCharging=No
bat.ExternalConnected=No
bat.FullyCharged=No
bat.InstantAmperage=18446744073709549616
bat.Voltage=11000
bat.Temperature=3150
df=/dev/disk3s5   971350180 817773556 108221000    89%    /System/Volumes/Data
"""


# ── what a host prints, and how it reads ──────────────────────────────────────────────────────


def test_a_linux_host_reads_every_part():
    read = parse_vitals(LINUX_OUT)
    assert read.disk == DiskReading(total=239313084 * KIB, free=5552164 * KIB)
    # The mouse publishes a Battery too, and is not the laptop's.
    assert read.power == Power(pct=41.0, status="discharging", ac=True, watts=-18.0)
    # The package sensor, not acpitz: a zone of another kind is never the CPU.
    assert read.thermal == Thermal(cpu_c=91.0, battery_c=36.5)
    assert read.load.cores == 8 and read.load.ticks == Ticks(busy=1500, total=10000)
    assert read.load.mem_used == 4000000 * KIB and read.load.swap_used == 1000000 * KIB


def test_a_macos_host_reads_every_part():
    read = parse_vitals(MAC_OUT)
    assert read.power == Power(pct=12.0, status="discharging", ac=False, watts=-22.0)
    assert read.thermal == Thermal(cpu_c=None, battery_c=31.5)
    assert read.load.cpu_busy == 2.4 and read.load.cores == 10
    assert read.disk.free == 108221000 * KIB


def test_a_desktop_has_no_battery_and_no_temperature_but_still_reads():
    read = parse_vitals("os=Linux x86_64\ncores=4\ndf=/dev/sda1 2000 500 1500 25% /\n")
    assert read.power is None and read.thermal is None and read.disk.total == 2000 * KIB


def test_a_sensor_name_holding_an_equals_sign_is_split_from_the_right():
    assert parse_vitals("tz.x86_pkg_temp=a=b=70000\n") is None  # not a zone type we know, and not a crash
    assert parse_vitals("hw.coretemp.temp1_input=70000\n").thermal == Thermal(cpu_c=70.0)


@pytest.mark.parametrize(
    "text", [None, "", "Welcome to box2\n", "motd=hello\n"], ids=["nothing", "empty", "banner", "a stray key"]
)
def test_output_with_no_reading_reads_as_nothing(text):
    assert parse_vitals(text) is None


@pytest.mark.skipif(shutil.which("sh") is None, reason="no sh")
def test_the_script_runs_in_a_posix_shell_and_reads_this_machine():
    """The real script, run here: every line it prints is one the parser reads, and it exits 0."""
    read = parse_vitals(run_one_shot(["sh", "-c", REMOTE_SCRIPT]))
    assert read is not None and read.disk is not None and read.load is not None and read.load.cores >= 1


def test_the_script_never_relays_the_battery_serial():
    assert "Serial" not in REMOTE_SCRIPT and "BatteryData" not in REMOTE_SCRIPT


def test_the_one_shot_runs_the_script_in_the_hosts_own_shell():
    argv = vitals_argv("box2", ("-o", "BatchMode=yes"))
    assert argv[:7] == ["ssh", "-o", "BatchMode=yes", "--", "box2", "sh", "-c"]
    assert argv[7].startswith("'exec 2>/dev/null")


def test_a_one_shot_returns_what_it_printed():
    assert run_one_shot(["sh", "-c", "echo row"]) == "row\n"


@pytest.mark.parametrize(
    "script, why",
    [("echo first >&2; echo 'last line' >&2; exit 3", "last line"), ("exit 3", "sh exited (3)")],
    ids=["its last stderr line", "its exit code"],
)
def test_a_failed_one_shot_says_why(script, why):
    with pytest.raises(subprocess.SubprocessError, match=why.replace("(", r"\(").replace(")", r"\)")):
        run_one_shot(["sh", "-c", script])


def test_a_one_shot_that_does_not_end_is_stopped():
    with pytest.raises(subprocess.SubprocessError, match="no answer in 0.2 s: the connection stalled"):
        run_one_shot(["sleep", "30"], timeout=0.2)


# ── when a check runs ──────────────────────────────────────────────────────────────────────────


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class World:
    """A checker whose machine, hosts and clocks are all the test's: `clock` moves both."""

    def __init__(self):
        self.clock = Clock()
        self.local = Vitals(disk=DiskReading(total=1000, free=400))
        self.local_reads = 0
        self.out: str | Exception = LINUX_OUT
        self.ran: list[list[str]] = []
        #: A host's check, held until the test runs it: `spawn` is the thread.
        self.pending: list = []
        self.history = History(clock=self.wall)
        self.checker = VitalsChecker(
            ssh_options=("-o", "BatchMode=yes"),
            history=self.history,
            read_local=self.read_local,
            run=self.run,
            clock=self.clock,
            wall=self.wall,
            spawn=self.spawn,
        )

    def wall(self):
        return 1_800_000_000 + self.clock.now

    def read_local(self):
        self.local_reads += 1
        if isinstance(self.local, Exception):
            raise self.local
        return self.local

    def run(self, argv):
        self.ran.append(argv)
        if isinstance(self.out, Exception):
            raise self.out
        return self.out

    def spawn(self, _name, work):
        self.pending.append(work)

    def finish(self):
        while self.pending:
            self.pending.pop(0)()


@pytest.fixture
def world():
    return World()


HOST_DISK = {"total": 239313084 * KIB, "free": 5552164 * KIB, "age_s": 0.0, "error": None}


def test_nothing_is_known_before_a_check(world):
    assert world.checker.disk("local") is None
    assert world.checker.snapshot("local") == {"age_s": None, "error": None, "power": None, "thermal": None, "load": None}


def test_this_machine_is_read_in_the_call(world):
    world.checker.want("local", None, 10)
    assert world.checker.disk("local") == {"total": 1000, "free": 400, "age_s": 0.0, "error": None}
    assert world.pending == []


def test_a_reading_new_enough_is_not_taken_again(world):
    world.checker.want("local", None, 10)
    world.clock.now += 9
    world.checker.want("local", None, 10)
    assert world.local_reads == 1 and world.checker.disk("local")["age_s"] == 9.0
    world.clock.now += 1
    world.checker.want("local", None, 10)
    assert world.local_reads == 2 and world.checker.disk("local")["age_s"] == 0.0


def test_a_host_is_read_off_the_callers_thread(world):
    world.checker.want("compute-0", "box2", 60)
    assert world.checker.disk("compute-0") is None and world.ran == []
    world.finish()
    assert world.ran == [vitals_argv("box2", ("-o", "BatchMode=yes"))]
    assert world.checker.disk("compute-0") == HOST_DISK
    snapshot = world.checker.snapshot("compute-0")
    assert snapshot["power"] == {
        "pct": 41.0,
        "status": "discharging",
        "ac": True,
        "watts": -18.0,
        "pct_per_h": None,
        "age_s": 0.0,
    }
    assert snapshot["thermal"] == {"cpu_c": 91.0, "battery_c": 36.5, "age_s": 0.0}
    assert snapshot["load"]["mem_total"] == 16000000 * KIB and snapshot["load"]["cpu_pct"] is None


def test_a_check_in_flight_is_not_started_twice(world):
    world.checker.want("compute-0", "box2", 60)
    world.clock.now += 3600
    world.checker.want("compute-0", "box2", 60)
    assert len(world.pending) == 1


def test_the_asker_sets_how_old_a_reading_may_be(world):
    world.checker.want("compute-0", "box2", 300)
    world.finish()
    world.clock.now += 61
    world.checker.want("compute-0", "box2", 300)
    assert world.pending == []
    world.checker.want("compute-0", "box2", 60)
    assert len(world.pending) == 1


def test_a_failed_check_keeps_the_last_reading_and_says_why(world):
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    world.clock.now += 60
    world.out = subprocess.SubprocessError("ssh: connect to host box2 port 22: Operation timed out")
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    assert world.checker.disk("compute-0") == {
        **HOST_DISK,
        "age_s": 60.0,
        "error": "ssh: connect to host box2 port 22: Operation timed out",
    }
    snapshot = world.checker.snapshot("compute-0")
    assert snapshot["power"]["pct"] == 41.0 and snapshot["power"]["age_s"] == 60.0 and snapshot["error"].startswith("ssh:")


def test_a_first_check_that_fails_reports_only_the_failure(world):
    world.out = OSError("no ssh on this machine")
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    assert world.checker.disk("compute-0") == {"total": None, "free": None, "age_s": None, "error": "no ssh on this machine"}
    assert world.checker.snapshot("compute-0")["power"] is None


def test_output_with_no_reading_is_a_failure(world):
    world.out = "Welcome to box2\n"
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    assert world.checker.disk("compute-0")["error"] == "the check printed nothing to read"


def test_a_part_missing_from_one_check_keeps_its_own_age(world):
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    world.clock.now += 60
    world.out = LINUX_OUT.replace("df=", "nodf=")
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    assert world.checker.disk("compute-0")["age_s"] == 60.0
    assert world.checker.snapshot("compute-0")["power"]["age_s"] == 0.0


def test_a_failure_is_tried_again_sooner_than_asked_and_no_sooner_than_the_retry(world):
    world.out = subprocess.SubprocessError("asleep")
    world.checker.want("compute-0", "box2", 3600)
    world.finish()
    world.clock.now += vitals_module.RETRY_SECONDS - 1
    world.checker.want("compute-0", "box2", 3600)
    assert world.pending == []
    world.clock.now += 1
    world.checker.want("compute-0", "box2", 3600)
    assert len(world.pending) == 1


def test_a_recovered_host_clears_its_failure(world):
    world.out = subprocess.SubprocessError("asleep")
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    world.out = LINUX_OUT
    world.clock.now += 60
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    assert world.checker.disk("compute-0")["error"] is None


def test_a_long_failure_is_clipped(world):
    world.out = subprocess.SubprocessError("x" * 500)
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    assert len(world.checker.disk("compute-0")["error"]) == vitals_module.ERROR_MAX


def test_an_unexpected_failure_costs_the_reading_not_the_call(world):
    world.local = ValueError("")
    world.checker.want("local", None, 10)
    assert world.checker.disk("local") == {"total": None, "free": None, "age_s": None, "error": "ValueError"}


def test_a_repointed_host_starts_over(world):
    world.checker.want("compute-0", "box2", 3600)
    world.finish()
    world.checker.want("compute-0", "box3", 3600)
    assert world.checker.disk("compute-0") is None
    world.finish()
    assert world.ran[-1] == vitals_argv("box3", ("-o", "BatchMode=yes"))


def test_an_answer_for_the_old_alias_never_lands_on_the_new_one(world):
    world.checker.want("compute-0", "box2", 3600)
    world.checker.want("compute-0", "box3", 3600)
    world.pending.pop(0)()  # box2's check ends after the host was re-pointed
    assert world.checker.disk("compute-0") is None
    assert world.history.last("compute-0") is None


def test_a_device_not_kept_is_forgotten(world):
    world.checker.want("local", None, 10)
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    world.checker.keep(["local"])
    assert world.checker.disk("compute-0") is None and world.checker.disk("local") is not None


def test_nothing_is_checked_after_close(world):
    world.checker.close()
    world.checker.want("local", None, 10)
    world.checker.want("compute-0", "box2", 60)
    assert world.local_reads == 0 and world.pending == []


# ── the point each check leaves ────────────────────────────────────────────────────────────────


def test_a_check_leaves_a_history_point(world):
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    point = world.history.last("compute-0")
    assert (point.ram, point.swap, point.battery, point.disk, point.temp, point.ac) == (
        25.0,
        1000000 * KIB,
        41.0,
        97.7,
        91.0,
        True,
    )
    assert point.cpu is None, "a first check has nothing to take a delta against"


def test_cpu_is_the_average_since_the_last_point(world):
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    world.clock.now += 60
    # 6000 more ticks, 3000 of them busy: half the machine, over exactly the minute the point stands for.
    world.out = LINUX_OUT.replace("cpu  1000 0 500 8000 500", "cpu  2500 0 2000 11000 500")
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    assert world.history.last("compute-0").cpu == 50.0
    assert world.checker.snapshot("compute-0")["load"]["cpu_pct"] == 50.0


def test_cpu_is_not_averaged_over_a_gap_nobody_watched(world):
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    world.clock.now += vitals_module.CPU_SPAN_MAX_SECONDS + 1
    world.out = LINUX_OUT.replace("cpu  1000 0 500 8000 500", "cpu  2500 0 2000 11000 500")
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    assert world.history.last("compute-0").cpu is None


def test_a_macos_host_reports_its_cpu_directly(world):
    world.out = MAC_OUT
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    assert world.history.last("compute-0").cpu == 24.0


def test_this_machine_read_every_few_seconds_leaves_a_point_a_minute(world):
    world.local = Vitals(load=Reading(cores=4, ticks=Ticks(busy=0, total=100)), disk=DiskReading(total=1000, free=400))
    for _ in range(12):
        world.checker.want("local", None, 10)
        world.clock.now += 10
    assert world.local_reads == 12
    assert len(world.history.series("local", span_s=3600, buckets=60)["disk"]) == 60
    kept = [value for value in world.history.series("local", span_s=3600, buckets=360)["disk"] if value is not None]
    assert len(kept) == 3


def test_a_battery_rate_reaches_the_snapshot(world):
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    world.clock.now += 1800
    world.out = LINUX_OUT.replace("capacity=41", "capacity=31")
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    assert world.checker.snapshot("compute-0")["power"]["pct_per_h"] == -20.0


def test_close_writes_the_history(tmp_path, world):
    history = History(tmp_path / "h.json", clock=world.wall)
    checker = VitalsChecker(history=history, read_local=world.read_local, clock=world.clock, wall=world.wall)
    checker.want("local", None, 10)
    assert not (tmp_path / "h.json").exists(), "a point is not a write: the file waits for SAVE_SECONDS"
    checker.close()
    assert History(tmp_path / "h.json", clock=world.wall).last("local") is not None


def test_a_real_checker_reads_this_machine():
    checker = VitalsChecker()
    checker.want("local", None, 10)
    reading = checker.disk("local")
    assert reading["error"] is None and 0 <= reading["free"] <= reading["total"]


def test_a_real_checker_reads_a_host_on_a_daemon_thread_of_its_own():
    """The default `spawn`, with only the one-shot faked: the caller's thread never runs the check,
    and a check still out when the bridge exits does not hold the process open."""
    ran_on = []
    started, release = threading.Event(), threading.Event()

    def run(_argv):
        ran_on.append(threading.current_thread())
        started.set()
        release.wait(5)
        return LINUX_OUT

    checker = VitalsChecker(run=run)
    checker.want("compute-0", "box2", 60)
    assert started.wait(5)
    assert checker.disk("compute-0") is None, "the call came back while the check was still out"
    release.set()
    ran_on[0].join(5)
    assert checker.disk("compute-0")["total"] == 239313084 * KIB
    assert ran_on[0] is not threading.current_thread() and ran_on[0].daemon
    assert ran_on[0].name == "devices-vitals-compute-0"
