"""Whether a plan has room for a review: every reading there can be, alone and beside the other one."""

from __future__ import annotations

import pytest
from test_reviewer import reported

from tldrack.claude_cli import PLAN_STOP_UTILIZATION, PlanLedger, plan_block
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
