"""The disk check: what a `df` row and a `statvfs` call mean, and when a check runs, is skipped, fails
and is forgotten. No test here reaches another machine: the one-shot is a seam."""

import subprocess
import threading

import pytest

from devices_plugin import disk
from devices_plugin.disk import DiskChecker, DiskReading, df_argv, parse_df, read_local_disk, run_one_shot

KIB = 1024

LINUX_DF = """Filesystem     1024-blocks      Used Available Capacity Mounted on
/dev/nvme0n1p2   239313084 221532176   5552164      98% /
"""
MAC_DF = """Filesystem   1024-blocks      Used Available Capacity  Mounted on
/dev/disk3s5   971350180 817773556 108221000    89%    /System/Volumes/Data
"""
SPACED_DF = """Filesystem             1024-blocks  Used Available Capacity Mounted on
//guest@nas/shared docs       1000   400       600      40% /Volumes/shared docs
"""


# ── what a reading is ──────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "text, total_kib, free_kib",
    [(LINUX_DF, 239313084, 5552164), (MAC_DF, 971350180, 108221000), (SPACED_DF, 1000, 600)],
    ids=["linux", "macos", "names with spaces"],
)
def test_a_df_row_is_read_by_its_numbers(text, total_kib, free_kib):
    assert parse_df(text) == DiskReading(total=total_kib * KIB, free=free_kib * KIB)


def test_the_last_row_that_reads_wins():
    two_rows = LINUX_DF + "/dev/sdb1   2000   500   1500   25% /home\n"
    assert parse_df(two_rows) == DiskReading(total=2000 * KIB, free=1500 * KIB)


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "Filesystem 1024-blocks Used Available Capacity Mounted on\n",
        "df: /nope: No such file or directory\n",
        "tmpfs 0 0 0 0% /x\n",
    ],
    ids=["nothing", "empty", "header only", "an error line", "a volume of no size"],
)
def test_text_without_a_row_reads_as_nothing(text):
    assert parse_df(text) is None


def test_more_available_than_there_is_reads_as_nothing():
    assert parse_df("/dev/x 100 0 200 0% /\n") is None


def test_this_machines_volume_is_read_in_bytes(tmp_path):
    reading = read_local_disk(tmp_path)
    assert reading.total > 0 and 0 <= reading.free <= reading.total


def test_a_path_that_is_not_there_raises(tmp_path):
    with pytest.raises(OSError):
        read_local_disk(tmp_path / "gone")


# ── the one-shot ───────────────────────────────────────────────────────────────────────────────


def test_the_one_shot_asks_the_hosts_own_shell_for_its_home_volume():
    assert df_argv("box2", ("-o", "BatchMode=yes")) == [
        "ssh",
        "-o",
        "BatchMode=yes",
        "--",
        "box2",
        "sh",
        "-c",
        "'df -Pk -- \"$HOME\"'",
    ]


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
    """A checker whose machine, hosts and clock are all the test's."""

    def __init__(self):
        self.clock = Clock()
        self.local = DiskReading(total=1000, free=400)
        self.local_reads = 0
        self.df: str | Exception = LINUX_DF
        self.ran: list[list[str]] = []
        #: A host's check, held until the test runs it: `spawn` is the thread.
        self.pending: list = []
        self.checker = DiskChecker(
            ssh_options=("-o", "BatchMode=yes"), read_local=self.read_local, run=self.run, clock=self.clock, spawn=self.spawn
        )

    def read_local(self):
        self.local_reads += 1
        if isinstance(self.local, Exception):
            raise self.local
        return self.local

    def run(self, argv):
        self.ran.append(argv)
        if isinstance(self.df, Exception):
            raise self.df
        return self.df

    def spawn(self, _name, work):
        self.pending.append(work)

    def finish(self):
        while self.pending:
            self.pending.pop(0)()


@pytest.fixture
def world():
    return World()


def test_nothing_is_known_before_a_check(world):
    assert world.checker.snapshot("local") is None


def test_this_machine_is_read_in_the_call(world):
    world.checker.want("local", None, 10)
    assert world.checker.snapshot("local") == {"total": 1000, "free": 400, "age_s": 0.0, "error": None}
    assert world.pending == []


def test_a_reading_new_enough_is_not_taken_again(world):
    world.checker.want("local", None, 10)
    world.clock.now += 9
    world.checker.want("local", None, 10)
    assert world.local_reads == 1 and world.checker.snapshot("local")["age_s"] == 9.0
    world.clock.now += 1
    world.checker.want("local", None, 10)
    assert world.local_reads == 2 and world.checker.snapshot("local")["age_s"] == 0.0


def test_a_host_is_read_off_the_callers_thread(world):
    world.checker.want("compute-0", "box2", 60)
    assert world.checker.snapshot("compute-0") is None and world.ran == []
    world.finish()
    assert world.ran == [df_argv("box2", ("-o", "BatchMode=yes"))]
    assert world.checker.snapshot("compute-0") == {"total": 239313084 * KIB, "free": 5552164 * KIB, "age_s": 0.0, "error": None}


def test_a_check_in_flight_is_not_started_twice(world):
    world.checker.want("compute-0", "box2", 60)
    world.clock.now += 3600
    world.checker.want("compute-0", "box2", 60)
    assert len(world.pending) == 1


def test_the_asker_sets_how_old_a_reading_may_be(world):
    world.checker.want("compute-0", "box2", 3600)
    world.finish()
    world.clock.now += 61
    world.checker.want("compute-0", "box2", 3600)
    assert world.pending == []
    world.checker.want("compute-0", "box2", 60)
    assert len(world.pending) == 1


def test_a_failed_check_keeps_the_last_reading_and_says_why(world):
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    world.clock.now += 60
    world.df = subprocess.SubprocessError("ssh: connect to host box2 port 22: Operation timed out")
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    assert world.checker.snapshot("compute-0") == {
        "total": 239313084 * KIB,
        "free": 5552164 * KIB,
        "age_s": 60.0,
        "error": "ssh: connect to host box2 port 22: Operation timed out",
    }


def test_a_first_check_that_fails_reports_only_the_failure(world):
    world.df = OSError("no ssh on this machine")
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    assert world.checker.snapshot("compute-0") == {"total": None, "free": None, "age_s": None, "error": "no ssh on this machine"}


def test_output_with_no_row_is_a_failure(world):
    world.df = "Welcome to box2\n"
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    assert world.checker.snapshot("compute-0")["error"] == "df printed no row to read"


def test_a_failure_is_tried_again_sooner_than_an_hour_and_no_sooner_than_asked(world):
    world.df = subprocess.SubprocessError("asleep")
    world.checker.want("compute-0", "box2", disk.IDLE_SECONDS)
    world.finish()
    world.clock.now += disk.RETRY_SECONDS - 1
    world.checker.want("compute-0", "box2", disk.IDLE_SECONDS)
    assert world.pending == []
    world.clock.now += 1
    world.checker.want("compute-0", "box2", disk.IDLE_SECONDS)
    assert len(world.pending) == 1


def test_a_recovered_host_clears_its_failure(world):
    world.df = subprocess.SubprocessError("asleep")
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    world.df = LINUX_DF
    world.clock.now += 60
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    assert world.checker.snapshot("compute-0")["error"] is None


def test_a_long_failure_is_clipped(world):
    world.df = subprocess.SubprocessError("x" * 500)
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    assert len(world.checker.snapshot("compute-0")["error"]) == disk.ERROR_MAX


def test_an_unexpected_failure_costs_the_reading_not_the_call(world):
    world.local = ValueError("")
    world.checker.want("local", None, 10)
    assert world.checker.snapshot("local") == {"total": None, "free": None, "age_s": None, "error": "ValueError"}


def test_a_repointed_host_starts_over(world):
    world.checker.want("compute-0", "box2", 3600)
    world.finish()
    world.checker.want("compute-0", "box3", 3600)
    assert world.checker.snapshot("compute-0") is None
    world.finish()
    assert world.ran[-1] == df_argv("box3", ("-o", "BatchMode=yes"))


def test_an_answer_for_the_old_alias_never_lands_on_the_new_one(world):
    world.checker.want("compute-0", "box2", 3600)
    world.checker.want("compute-0", "box3", 3600)
    world.df = SPACED_DF
    world.pending.pop(0)()  # box2's check ends after the host was re-pointed
    assert world.checker.snapshot("compute-0") is None


def test_a_device_not_kept_is_forgotten(world):
    world.checker.want("local", None, 10)
    world.checker.want("compute-0", "box2", 60)
    world.finish()
    world.checker.keep(["local"])
    assert world.checker.snapshot("compute-0") is None and world.checker.snapshot("local") is not None


def test_nothing_is_checked_after_close(world):
    world.checker.close()
    world.checker.want("local", None, 10)
    world.checker.want("compute-0", "box2", 60)
    assert world.local_reads == 0 and world.pending == []


def test_a_real_checker_reads_this_machine():
    checker = DiskChecker()
    checker.want("local", None, 10)
    reading = checker.snapshot("local")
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
        return LINUX_DF

    checker = DiskChecker(run=run)
    checker.want("compute-0", "box2", 60)
    assert started.wait(5)
    assert checker.snapshot("compute-0") is None, "the call came back while the check was still out"
    release.set()
    ran_on[0].join(5)
    assert checker.snapshot("compute-0")["total"] == 239313084 * KIB
    assert ran_on[0] is not threading.current_thread() and ran_on[0].daemon
    assert ran_on[0].name == "devices-disk-compute-0"
