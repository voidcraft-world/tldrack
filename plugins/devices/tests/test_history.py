"""A day of points: kept a minute apart, aged out, bucketed for a graph, a battery's rate read off them, and
a copy that outlives a restart. Every value is invented."""

import json

import pytest

from devices_plugin import history as history_module
from devices_plugin.history import MIN_STEP_SECONDS, SAVE_SECONDS, SPAN_SECONDS, History, Point, bucket_series, default_path

T0 = 1_800_000_000.0


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


def test_points_closer_than_a_minute_are_not_kept(clock):
    history = History(clock=clock)
    assert history.record("box", "a", Point(T0, cpu=10))
    assert not history.record("box", "a", Point(T0 + MIN_STEP_SECONDS - 1, cpu=20))
    assert history.record("box", "a", Point(T0 + MIN_STEP_SECONDS, cpu=30))
    assert history.last("box").cpu == 30


def test_a_day_old_point_is_dropped(clock):
    history = History(clock=clock)
    history.record("box", "a", Point(T0, cpu=1))
    history.record("box", "a", Point(T0 + SPAN_SECONDS + 1, cpu=2))
    assert history.series("box", span_s=SPAN_SECONDS * 2, buckets=2, now=T0 + SPAN_SECONDS + 1)["cpu"] == [None, 2.0]


def test_a_repointed_device_starts_its_day_over(clock):
    history = History(clock=clock)
    history.record("box", "a", Point(T0, cpu=1))
    history.record("box", "b", Point(T0 + 60, cpu=2))
    assert history.series("box", span_s=120, buckets=2, now=T0 + 120)["cpu"] == [None, 2.0]


def test_a_bucket_is_the_mean_of_its_points_and_empty_is_none(clock):
    history = History(clock=clock)
    for minute, (cpu, swap) in enumerate([(10, 1000), (30, 2001), (None, None)]):
        history.record("box", "a", Point(T0 + minute * 60, cpu=cpu, swap=swap))
    series = history.series("box", span_s=600, buckets=5, now=T0 + 480)
    # Buckets of 120 s from T0 − 120: the first two points share the second bucket, the third is the third.
    assert series["cpu"] == [None, 20.0, None, None, None]
    assert series["swap"] == [None, 1500.0, None, None, None]
    assert set(series) == set(history_module.FIELDS)


def test_series_includes_both_endpoints_and_starts_a_new_bucket_at_each_boundary():
    points = [
        Point(T0 - 1, cpu=90),
        Point(T0, cpu=10, swap=100),
        Point(T0 + 59, cpu=10.3, swap=103),
        Point(T0 + 60, cpu=20),
        Point(T0 + 180, cpu=40, ram=55),
        Point(T0 + 181, cpu=90),
    ]
    series = bucket_series(points, span_s=180, buckets=3, end=T0 + 180)
    assert series["cpu"] == [10.2, 20, 40]
    assert series["swap"] == [102, None, None]
    assert series["ram"] == [None, None, 55]


def test_an_unknown_device_is_all_gaps(clock):
    assert History(clock=clock).series("nobody", span_s=60, buckets=3) == {field: [None] * 3 for field in history_module.FIELDS}


@pytest.mark.parametrize(
    "points, rate",
    [
        ([(0, 80, False), (900, 75, False)], -20.0),
        ([(0, 30, True), (1800, 40, True)], 20.0),
        ([(0, 80, False), (300, 79, False)], None),
        ([(0, 50, False), (1200, 60, True), (1500, 61, True)], None),
        ([(0, 50, False), (1200, 40, True), (1800, 41, True), (2400, 42, True)], 6.0),
        ([(0, 90, False), (4000, 80, False), (5000, 70, False)], -36.0),
    ],
    ids=["draining", "charging", "too short to call", "plugged in just now", "only since the plug", "only the last hour"],
)
def test_a_battery_rate_is_the_trailing_run_with_one_charger_state(clock, points, rate):
    history = History(clock=clock)
    for at, charge, ac in points:
        history.record("box", "a", Point(T0 + at, battery=charge, ac=ac))
    assert history.battery_rate("box") == rate


def test_the_file_waits_for_its_interval_then_reloads_as_it_was(tmp_path, clock):
    path = tmp_path / "state" / "devices-history.json"
    history = History(path, clock=clock)
    history.record("box", "a", Point(T0, cpu=12.5, ram=40, swap=1024, battery=77, disk=61.2, temp=70.5, ac=True))
    assert not path.exists()
    clock.now += SAVE_SECONDS
    history.record("box", "a", Point(clock.now, cpu=13))
    assert path.exists() and oct(path.stat().st_mode & 0o777) == "0o600"
    again = History(path, clock=clock)
    assert again.series("box", span_s=SAVE_SECONDS * 2, buckets=2, now=clock.now + 1)["battery"] == [77.0, None]
    assert again.last("box").cpu == 13


def test_a_point_from_a_day_ago_is_not_reloaded(tmp_path, clock):
    path = tmp_path / "devices-history.json"
    history = History(path, clock=clock)
    history.record("box", "a", Point(T0, cpu=1))
    history.save(force=True)
    clock.now += SPAN_SECONDS + 1
    assert History(path, clock=clock).last("box") is None


@pytest.mark.parametrize(
    "body",
    [
        "not json",
        json.dumps({"version": 99, "devices": {}}),
        json.dumps({"version": 1, "devices": []}),
        json.dumps(
            {"version": 1, "devices": {"box": {"points": [[T0, "x", 1, 1, 1, 1, 1, "maybe"], [T0, 1], "row", [None] * 8]}}}
        ),
    ],
    ids=["not json", "another version", "not an object", "broken points"],
)
def test_a_broken_file_reads_as_what_survives_of_it(tmp_path, clock, body):
    path = tmp_path / "devices-history.json"
    path.write_text(body)
    history = History(path, clock=clock)
    last = history.last("box")
    assert last is None or (last.cpu is None and last.ram == 1 and last.ac is None)


def test_with_no_state_directory_nothing_is_written(tmp_path, monkeypatch):
    monkeypatch.delenv("TLDRACK_STATE_DIR", raising=False)
    assert default_path() is None
    monkeypatch.setenv("TLDRACK_STATE_DIR", str(tmp_path))
    assert default_path() == tmp_path / "devices-history.json"
