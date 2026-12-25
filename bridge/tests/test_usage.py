import json

import pytest

from tldrack.usage import CONFIRMED_WRITE_SECONDS, UsageLimitsStore, parse_usage_limits


# ── parse_usage_limits ──────────────────────────────────────────────────


def test_parse_both_windows():
    payload = {
        "rate_limits": {
            "five_hour": {"used_percentage": 23.5, "resets_at": 1738425600},
            "seven_day": {"used_percentage": 41, "resets_at": 1738857600},
        }
    }
    assert parse_usage_limits(payload) == {
        "five_hour": {"used_percentage": 23.5, "resets_at": 1738425600.0},
        "seven_day": {"used_percentage": 41.0, "resets_at": 1738857600.0},
    }


def test_parse_five_hour_only():
    payload = {"rate_limits": {"five_hour": {"used_percentage": 7}}}
    assert parse_usage_limits(payload) == {"five_hour": {"used_percentage": 7.0}}


def test_parse_absent_rate_limits_is_empty():
    # Non-subscriber statuslines simply lack rate_limits — valid no-op.
    assert parse_usage_limits({}) == {}
    assert parse_usage_limits({"model": {"display_name": "Opus"}}) == {}


def test_parse_extra_window_keys_dropped():
    payload = {"rate_limits": {"five_hour": {"used_percentage": 1, "surprise": True}}}
    assert parse_usage_limits(payload) == {"five_hour": {"used_percentage": 1.0}}


def test_parse_unknown_windows_ignored():
    payload = {"rate_limits": {"monthly": {"used_percentage": 99}}}
    assert parse_usage_limits(payload) == {}


def test_parse_iso_resets_at_becomes_epoch():
    payload = {"rate_limits": {"five_hour": {"used_percentage": 5, "resets_at": "2026-07-18T12:00:00+00:00"}}}
    parsed = parse_usage_limits(payload)
    assert parsed["five_hour"]["resets_at"] == pytest.approx(1784376000.0)


def test_parse_rate_limits_not_dict_raises():
    with pytest.raises(ValueError):
        parse_usage_limits({"rate_limits": "nope"})


def test_parse_window_not_dict_raises():
    with pytest.raises(ValueError):
        parse_usage_limits({"rate_limits": {"five_hour": 42}})


def test_parse_missing_used_percentage_raises():
    with pytest.raises(ValueError):
        parse_usage_limits({"rate_limits": {"five_hour": {"resets_at": 1}}})


def test_parse_non_numeric_used_percentage_raises():
    for bad in ("41%", True, None, [41]):
        with pytest.raises(ValueError):
            parse_usage_limits({"rate_limits": {"five_hour": {"used_percentage": bad}}})


def test_parse_bad_resets_at_raises():
    for bad in (True, "soon", [1]):
        with pytest.raises(ValueError):
            parse_usage_limits({"rate_limits": {"five_hour": {"used_percentage": 1, "resets_at": bad}}})


# ── UsageLimitsStore ────────────────────────────────────────────────────


def test_store_empty_returns_none():
    assert UsageLimitsStore().get() is None


def test_store_roundtrip_with_age():
    store = UsageLimitsStore()
    store.set({"five_hour": {"used_percentage": 12.0}})
    result = store.get()
    assert result["five_hour"] == {"used_percentage": 12.0}
    assert result["age_seconds"] >= 0


def test_store_last_writer_wins():
    store = UsageLimitsStore()
    store.set({"five_hour": {"used_percentage": 12.0}})
    store.set({"seven_day": {"used_percentage": 50.0}})
    result = store.get()
    assert "five_hour" not in result
    assert result["seven_day"] == {"used_percentage": 50.0}


def test_store_returns_copies():
    store = UsageLimitsStore()
    store.set({"five_hour": {"used_percentage": 12.0}})
    store.get()["five_hour"]["used_percentage"] = 99.0
    assert store.get()["five_hour"]["used_percentage"] == 12.0


# ── per-account slots ─────────────────────────────────────────────────────


def test_two_accounts_no_longer_overwrite_each_other():
    store = UsageLimitsStore()
    store.set({"five_hour": {"used_percentage": 10.0}}, "claude-a")
    store.set({"five_hour": {"used_percentage": 80.0}}, "claude-b")
    assert store.get("claude-a")["five_hour"]["used_percentage"] == 10.0
    assert store.get("claude-b")["five_hour"]["used_percentage"] == 80.0
    assert set(store.by_profile()) == {"claude-a", "claude-b"}


def test_the_legacy_slot_prefers_the_default_account_over_the_latest():
    # The old single-slot readers (3D bar, a native client) must stop flipping: the
    # default account wins even when another reported more recently.
    store = UsageLimitsStore()
    store.set({"five_hour": {"used_percentage": 10.0}}, "claude-a")
    store.set({"five_hour": {"used_percentage": 80.0}}, "claude-b")
    assert store.get_preferred("claude-a")["five_hour"]["used_percentage"] == 10.0


def test_the_legacy_slot_falls_back_to_the_latest_report():
    store = UsageLimitsStore()
    store.set({"five_hour": {"used_percentage": 80.0}}, "claude-b")
    assert store.get_preferred("claude-a")["five_hour"]["used_percentage"] == 80.0
    assert UsageLimitsStore().get_preferred("claude-a") is None


def test_an_unattributed_report_is_not_listed_per_profile():
    store = UsageLimitsStore()
    store.set({"five_hour": {"used_percentage": 1.0}})
    assert store.by_profile() == {}
    assert store.get()["five_hour"]["used_percentage"] == 1.0


# ── persistence + reset expiry (usage.py § WHY THE PER-ACCOUNT SLOTS PERSIST) ──


class Clock:
    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


WEEK = {"seven_day": {"used_percentage": 100.0, "resets_at": 1_100_000.0}}


def test_a_spent_account_survives_a_restart(tmp_path):
    path = tmp_path / "usage-limits.json"
    clock = Clock()
    UsageLimitsStore(path, clock=clock).set(WEEK, "claude-a")
    clock.now += 600
    reloaded = UsageLimitsStore(path, clock=clock)
    view = reloaded.by_profile()["claude-a"]
    assert view["seven_day"]["used_percentage"] == 100.0
    assert view["age_seconds"] == 600.0


def test_a_window_past_its_reset_is_dropped_live_and_on_reload(tmp_path):
    path = tmp_path / "usage-limits.json"
    clock = Clock()
    store = UsageLimitsStore(path, clock=clock)
    store.set({**WEEK, "five_hour": {"used_percentage": 40.0, "resets_at": 1_000_100.0}}, "claude-a")
    clock.now = 1_000_200.0
    assert "five_hour" not in store.get("claude-a")
    assert UsageLimitsStore(path, clock=clock).get("claude-a")["seven_day"]["used_percentage"] == 100.0
    clock.now = 1_100_001.0
    assert store.get("claude-a") is None
    assert store.by_profile() == {}
    assert UsageLimitsStore(path, clock=clock).by_profile() == {}


def test_an_unchanged_report_neither_rewrites_the_file_nor_resets_the_age(tmp_path):
    path = tmp_path / "usage-limits.json"
    clock = Clock()
    store = UsageLimitsStore(path, clock=clock)
    store.set(WEEK, "claude-a")
    written = path.stat().st_mtime_ns
    clock.now += 30
    store.set(WEEK, "claude-a")
    assert path.stat().st_mtime_ns == written
    assert store.get("claude-a")["age_seconds"] == 30.0


def test_the_unattributed_slot_is_never_written(tmp_path):
    path = tmp_path / "usage-limits.json"
    UsageLimitsStore(path).set(WEEK)
    assert not path.exists()


def test_a_corrupt_file_or_entry_is_ignored(tmp_path):
    path = tmp_path / "usage-limits.json"
    path.write_text("{nope")
    assert UsageLimitsStore(path).by_profile() == {}
    path.write_text(
        '{"version": 1, "profiles": {"Bad Id": {"windows": {}, "at": 1}, '
        '"claude-a": {"windows": {"seven_day": {"used_percentage": "x"}}, "at": 1}, '
        '"claude-c": {"windows": {"seven_day": {"used_percentage": 5}}, "at": 1}}}'
    )
    assert set(UsageLimitsStore(path).by_profile()) == {"claude-c"}


# ── The highest reading: what a review is let go on ───────────────────────


def _windows(five_hour: float, seven_day: float, resets_at: float = 9_000.0) -> dict:
    return {
        "five_hour": {"used_percentage": five_hour, "resets_at": resets_at},
        "seven_day": {"used_percentage": seven_day, "resets_at": 99_000.0},
    }


def _used(view: dict | None) -> tuple:
    assert view is not None
    return tuple(view[name]["used_percentage"] for name in ("five_hour", "seven_day") if name in view) + (view["age_seconds"],)


def test_an_idle_pane_neither_lowers_the_highest_reading_nor_makes_it_young(tmp_path):
    now = [1_000.0]
    store = UsageLimitsStore(tmp_path / "usage.json", clock=lambda: now[0])
    store.set(_windows(40.0, 12.0), "one")
    now[0] = 5_000.0
    store.set(_windows(98.0, 13.0), "one")
    now[0] = 5_600.0
    store.set(_windows(40.0, 12.0, resets_at=9_001.0), "one")  # its own last response, posted again
    assert _used(store.get("one")) == (40.0, 12.0, 0.0), "the latest report, as before"
    assert _used(store.highest("one")) == (98.0, 13.0, 600.0)
    again = UsageLimitsStore(tmp_path / "usage.json", clock=lambda: now[0])
    assert _used(again.highest("one")) == (98.0, 13.0, 600.0), "another process reads the same"
    store.set(_windows(98.0, 14.0), "one")
    assert _used(store.highest("one")) == (98.0, 14.0, 0.0), "one window that rose makes both a new reading"


def test_the_highest_reading_starts_again_with_each_window(tmp_path):
    now = [1_000.0]
    store = UsageLimitsStore(clock=lambda: now[0])
    store.set(_windows(98.0, 20.0), "one")
    now[0] = 9_500.0
    store.set(_windows(98.0, 20.0), "one")  # an idle pane, of a window that is over
    assert _used(store.highest("one")) == (20.0, 8_500.0)
    store.set(_windows(3.0, 21.0, resets_at=27_000.0), "one")
    assert _used(store.highest("one")) == (3.0, 21.0, 0.0)
    assert store.highest("two") is None


def test_a_new_response_at_the_same_percentage_makes_the_highest_reading_young(tmp_path):
    """A plan in steady use stays at one percentage for hours, and its reading is no older for it."""
    now = [1_000.0]
    store = UsageLimitsStore(tmp_path / "usage.json", clock=lambda: now[0])
    store.set(_windows(40.0, 12.0), "one")
    now[0] = 6_000.0
    store.set(_windows(40.0, 12.0), "one")
    assert _used(store.highest("one")) == (40.0, 12.0, 5_000.0), "nothing says the report is of a new response"
    store.set(_windows(40.0, 12.0, resets_at=9_001.0), "one", answered_since=5_990.0)
    assert _used(store.highest("one")) == (40.0, 12.0, 10.0), "the response is at most as old as the last word before it"
    again = UsageLimitsStore(tmp_path / "usage.json", clock=lambda: now[0])
    assert _used(again.highest("one")) == (40.0, 12.0, 10.0), "another process reads the same"


@pytest.mark.parametrize(
    "report",
    [
        _windows(39.0, 12.0),
        _windows(40.0, 11.0),
        _windows(40.0, 12.0, resets_at=8_000.0),
        {"seven_day": _windows(40.0, 12.0)["seven_day"]},
        {"five_hour": {"used_percentage": 40.0}, "seven_day": _windows(40.0, 12.0)["seven_day"]},
    ],
    ids=["a lower five-hour", "a lower week", "another window", "a window left out", "a window with no reset"],
)
def test_a_response_that_does_not_repeat_every_window_confirms_nothing(report):
    now = [1_000.0]
    store = UsageLimitsStore(clock=lambda: now[0])
    store.set(_windows(40.0, 12.0), "one")
    now[0] = 6_000.0
    store.set(report, "one", answered_since=5_990.0)
    assert _used(store.highest("one")) == (40.0, 12.0, 5_000.0)


def test_a_session_at_work_does_not_write_the_file_at_each_response(tmp_path):
    path, now = tmp_path / "usage.json", [1_000.0]
    store = UsageLimitsStore(path, clock=lambda: now[0])
    store.set(_windows(40.0, 12.0), "one")
    written = path.read_text()
    now[0] = 1_000.0 + CONFIRMED_WRITE_SECONDS - 1
    store.set(_windows(40.0, 12.0), "one", answered_since=now[0])
    assert path.read_text() == written and _used(store.highest("one"))[-1] == 0.0
    now[0] += 1
    store.set(_windows(40.0, 12.0), "one", answered_since=now[0])
    assert path.read_text() != written
    assert store.get("one")["age_seconds"] == CONFIRMED_WRITE_SECONDS, "the latest report's age is still since it moved"


def test_a_window_with_no_reset_is_not_in_the_highest_reading():
    store = UsageLimitsStore()
    store.set({"five_hour": {"used_percentage": 7.0}}, "one")
    assert store.highest("one") is None and store.get("one") is not None


@pytest.mark.parametrize("highest", [None, 3, {"at": "x"}, {"at": 1, "windows": {"five_hour": 1}}])
def test_a_file_from_before_the_highest_reading_starts_from_its_latest(tmp_path, highest):
    entry = {"at": 1_000.0, "windows": _windows(40.0, 12.0), **({"highest": highest} if highest is not None else {})}
    (tmp_path / "usage.json").write_text(json.dumps({"version": 1, "profiles": {"one": entry}}))
    store = UsageLimitsStore(tmp_path / "usage.json", clock=lambda: 1_600.0)
    assert _used(store.highest("one")) == (40.0, 12.0, 600.0)
