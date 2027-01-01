"""When a low disk is worth a push, and when it was already said (tldrack/low_disk.py)."""

import pytest

from tldrack.low_disk import GB, LowDiskWatch, Space, floor_bytes, level_of, parse_floor_gb
from tldrack.notify import NotifyConfig, NotifyDaemon, parse_notify_file, serialize_notify_file
from tldrack.sinks import PRIORITY_DEFAULT, PRIORITY_HIGH

TOPIC = "tldrack-ops-abcdefghijklmnop"
BIG = 1000 * GB


class Disk:
    """A 1 TB disk with `free_gb` left, and the pushes it caused."""

    def __init__(self, path, free_gb=500, accepts=True):
        self.path, self.free_gb, self.accepts, self.sent = path, free_gb, accepts, []
        self.restart()

    def restart(self):
        self.watch = LowDiskWatch(self.path, lambda: Space(BIG, int(self.free_gb * GB)))

    def look(self, free_gb, now=0.0, floor_gb=None):
        self.free_gb = free_gb

        def send(title, body, priority):
            self.sent.append((title, body, priority))
            return self.accepts

        return self.watch.tick(now, floor_gb, send)


@pytest.fixture
def disk(tmp_path):
    return Disk(tmp_path / "low-disk.json")


def test_one_push_under_the_floor_and_one_more_when_almost_full(disk):
    assert [disk.look(gb) for gb in (60, 49, 48, 30, 14, 5)] == [False, True, False, False, True, False]
    assert disk.sent == [
        ("Disk low · 49 GB left", "of 1000 GB", PRIORITY_DEFAULT),
        ("Disk almost full · 14 GB left", "of 1000 GB", PRIORITY_HIGH),
    ]


def test_a_fall_straight_to_almost_full_is_one_push(disk):
    assert [disk.look(gb) for gb in (200, 9, 9)] == [False, True, False]


def test_space_that_moves_around_the_line_is_said_once_until_it_is_well_clear(disk):
    assert [disk.look(gb) for gb in (49, 52, 49, 58, 49)] == [True, False, False, False, False]
    assert [disk.look(gb) for gb in (61, 49)] == [False, True]


def test_a_restart_does_not_say_it_again(disk):
    disk.look(49)
    disk.restart()
    assert not disk.look(48) and disk.look(10)


def test_a_push_that_failed_is_tried_again_later(disk):
    disk.accepts = False
    assert not disk.look(49, now=0) and not disk.look(49, now=60)
    assert len(disk.sent) == 1, "no retry storm"
    disk.accepts = True
    assert disk.look(49, now=3600)


def test_an_unreadable_disk_or_state_file_is_no_error(tmp_path):
    def unreadable():
        raise OSError

    assert not LowDiskWatch(tmp_path / "a.json", unreadable).tick(0, None, lambda *_: True)
    (tmp_path / "b.json").write_text("[]")
    assert LowDiskWatch(tmp_path / "b.json", lambda: Space(BIG, GB)).tick(0, None, lambda *_: True)


def test_the_floor_is_fifty_gb_a_tenth_of_a_small_disk_or_what_the_file_says():
    assert floor_bytes(BIG, None) == 50 * GB and floor_bytes(250 * GB, None) == 25 * GB
    assert floor_bytes(BIG, 80) == 80 * GB
    assert level_of(0, floor_bytes(BIG, 0), "ok") == "ok", "0 turns it off"
    assert [parse_floor_gb(raw) for raw in (80, 0, -1, True, "50", None)] == [80, 0, None, None, None, None]


def test_the_floor_round_trips_through_notify_json():
    config = parse_notify_file('{"topic": "%s", "low_disk_gb": 80}' % TOPIC)
    assert parse_notify_file(serialize_notify_file(config)).low_disk_gb == 80


@pytest.mark.parametrize("presence, enabled, pushes", [(0, None, 1), (3, None, 1), (0, False, 0)])
def test_the_notifier_says_it_with_a_page_open_too_and_never_when_pushes_are_off(tmp_path, presence, enabled, pushes):
    published = []

    class Sink:
        name = "fake"

        def publish(self, **kwargs):
            published.append(kwargs)
            return True

    class Store:
        def get(self):
            return NotifyConfig(topic=TOPIC, explicit_enabled=enabled)

    daemon = NotifyDaemon(
        config_store=Store(),
        read_sessions=list,
        read_presence_count=lambda: presence,
        sink_factory=lambda _config: Sink(),
        low_disk=LowDiskWatch(tmp_path / "low-disk.json", lambda: Space(BIG, 40 * GB)),
    )
    daemon.tick(now=1.0)
    daemon.tick(now=11.0)
    assert [push["title"] for push in published] == ["Disk low · 40 GB left"] * pushes
