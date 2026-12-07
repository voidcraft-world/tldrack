"""What a `df` row and a `statvfs` call mean. When a disk is checked: test_vitals.py."""

import pytest

from devices_plugin.disk import DiskReading, parse_df, read_local_disk, used_pct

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


def test_used_is_a_share_of_the_whole():
    assert used_pct(DiskReading(total=1000, free=250)) == 75.0
    assert used_pct(DiskReading(total=0, free=0)) is None
