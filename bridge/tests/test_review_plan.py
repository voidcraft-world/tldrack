"""Whether a plan has room for a review: every reading there can be, alone and beside the other one."""

from __future__ import annotations

from functools import partial

import pytest
from test_reviewer import reported

from tldrack import main as main_module
from tldrack import review_cli
from tldrack.auto_reviews import STOPS
from tldrack.claude_cli import PLAN_STOP_UTILIZATION, PlanLedger, plan_block
from tldrack.profiles import Profile, ProfileRegistry
from tldrack.review_plan import PLAN_READING_MAX_AGE_SECONDS, plan_room

NOW = 1_000_000.0
STALE = PLAN_READING_MAX_AGE_SECONDS + 1


def ledger(five_hour, seven_day, *, age=60.0, overage=False, resets_at=NOW + 9_000) -> PlanLedger:
    plans = PlanLedger(clock=lambda: NOW - age)
    one = {"utilization": five_hour, "resets_at": resets_at}
    plans.set("one", {"overage": overage, "five_hour": one, "seven_day": {"utilization": seven_day, "resets_at": None}})
    return plans


NONE = PlanLedger()


@pytest.mark.parametrize(
    ("plans", "usage", "reason"),
    [
        (NONE, None, "plan_unknown"),
        (NONE, reported(12.0, 5.0, STALE), "plan_unknown"),
        (ledger(0.12, 0.05, age=STALE), None, "plan_unknown"),
        (ledger(0.12, 0.05, age=-60), None, "plan_unknown"),
        (ledger(0.12, 0.05, age=STALE), reported(12.0, 5.0, STALE), "plan_unknown"),
        (NONE, reported(12.0, 5.0, PLAN_READING_MAX_AGE_SECONDS), None),
        (ledger(0.12, 0.05), None, None),
        (ledger(0.12, 0.05), reported(12.0, 5.0, STALE), None),
        (ledger(0.12, 0.05, age=STALE), reported(12.0, 5.0), None),
        (NONE, reported(100 * PLAN_STOP_UTILIZATION, 5.0), "plan_window"),
        (NONE, reported(12.0, 98.0), "plan_window"),
        (NONE, reported(97.9, 97.9), None),
        (NONE, reported(99.0, 5.0, STALE), "plan_window"),
        (ledger(0.12, 0.05), reported(99.0, 5.0), "plan_window"),
        (ledger(0.98, 0.05), reported(12.0, 5.0), "plan_window"),
        (ledger(0.12, 0.05, overage=True), reported(12.0, 5.0), "plan_window"),
        (NONE, {"five_hour": {"used_percentage": 12.0}, "age_seconds": 1.0}, "plan_unknown"),
        (NONE, reported(float("nan"), 5.0), "plan_unknown"),
        (ledger(None, 0.05), None, "plan_unknown"),
        (ledger(0.12, 0.05, resets_at=NOW - 1), None, "plan_unknown"),
    ],
    ids=[
        "nothing read", "usage stale", "ledger stale", "ledger from the future", "both stale", "usage at the age limit",
        "ledger alone", "ledger fresh, usage stale", "usage fresh, ledger stale", "usage full now", "usage full this week",
        "just under", "full, however old", "full in usage only", "full in the ledger only", "in overage",
        "one window only", "no number", "ledger with no number", "a window that has reset",
    ],
)  # fmt: skip
def test_a_review_goes_only_on_a_fresh_reading_with_room(plans, usage, reason) -> None:
    room = plan_room("one", plans, lambda _account: usage, NOW)
    assert room.reason == reason and room.said


def test_the_other_callers_still_go_with_nothing_read() -> None:
    assert plan_block(NONE.get("one"), NOW) is None


# ── A plan with no five-hour window ──────────────────────────────────────────
# Only the operator's `five_hour_limit: false` on the profile says so.


def weekly(used: float, age: float = 60.0) -> dict:
    return {"seven_day": {"used_percentage": used}, "age_seconds": age}


@pytest.mark.parametrize(
    ("limit", "plans", "usage", "reason"),
    [
        (False, NONE, weekly(40.0), None),
        (False, ledger(None, 0.4), None, None),
        (None, NONE, weekly(40.0), "plan_unknown"),
        (True, NONE, weekly(40.0), "plan_unknown"),
        (False, NONE, weekly(40.0, STALE), "plan_unknown"),
        (False, NONE, weekly(100 * PLAN_STOP_UTILIZATION), "plan_window"),
        (False, ledger(0.98, None), weekly(40.0), "plan_window"),
        (False, NONE, reported(98.0, 40.0), "plan_window"),
        (False, NONE, reported(98.0, 40.0, STALE), "plan_window"),
        (False, ledger(0.12, None, age=STALE), weekly(40.0), "plan_unknown"),
        (False, NONE, reported(12.0, 40.0), None),
        (False, NONE, None, "plan_unknown"),
        (False, ledger(None, 0.4, overage=True), weekly(40.0), "plan_window"),
    ],
    ids=[
        "weekly alone", "weekly alone in the ledger", "nothing said", "said to have one", "weekly stale", "weekly full",
        "five-hour full in the ledger", "five-hour full in usage", "five-hour full, however old",
        "a five-hour reading overrides the setting", "both windows", "nothing read", "in overage",
    ],
)  # fmt: skip
def test_only_the_setting_makes_the_weekly_window_enough(limit, plans, usage, reason) -> None:
    room = plan_room("one", plans, lambda _account: usage, NOW, {"one": limit}.get)
    assert room.reason == reason and room.said


def test_what_is_said_names_only_the_windows_the_plan_has() -> None:
    def said(usage) -> str:
        return plan_room("one", NONE, lambda _account: usage, NOW, lambda _account: False).said

    assert "seven_day 40%" in said(weekly(40.0)) and "five_hour" not in said(weekly(40.0))
    assert "five_hour 12%" in said(reported(12.0, 40.0)) and "seven_day 40%" in said(reported(12.0, 40.0))
    assert said(None).startswith("no reading of seven_day from the last 60 min")


def test_both_setups_read_the_setting_of_the_logins_profile(monkeypatch, tmp_path) -> None:
    rows = [("said", "claude", False), ("unsaid", "claude", None), ("other", "codex", False)]
    found = [Profile(name, name, kind, str(tmp_path / name), True, five_hour_limit=limit) for name, kind, limit in rows]
    registry = ProfileRegistry(found, "said", home=tmp_path, source="file", which=lambda _name: None)
    monkeypatch.setattr(review_cli, "load_profiles", lambda log: registry)

    def no_usage(_account):
        return None

    for setup in (main_module.bridge_review_setup(registry, NONE, no_usage), review_cli._call_setup()):
        assert setup.five_hour_limit("said") is False
        assert [setup.five_hour_limit(name) for name in ("unsaid", "other", "gone", "")] == [None] * 4
    assert main_module.bridge_review_setup(None, NONE, no_usage).five_hour_limit("said") is None


@pytest.mark.parametrize(
    ("five_hour", "seven_day", "waits", "press"),
    [
        (69.0, 79.0, None, None),
        (70.0, 5.0, "plan_window", None),
        (12.0, 80.0, "plan_window", None),
        (98.0, 5.0, "plan_window", "plan_window"),
    ],
)
def test_a_caller_that_can_wait_leaves_more_of_the_plan(five_hour, seven_day, waits, press) -> None:
    usage = reported(five_hour, seven_day)
    asked = partial(plan_room, "one", NONE, lambda _account: usage, NOW)
    assert (asked(stops=STOPS).reason, asked().reason) == (waits, press)
