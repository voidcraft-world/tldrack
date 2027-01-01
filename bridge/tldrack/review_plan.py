"""Whether a Claude plan has room for a review. For a review, not knowing means no.

A CALLER THAT CAN WAIT brings its own `stops`, lower than PLAN_STOP_UTILIZATION, and leaves the rest of the plan to the
operator's work: a plugin's question (`subscription_calls.py`) and an automatic review (`auto_reviews.py`). The readings, their age and what is needed are the same for everyone.

WHY IT IS STRICTER THAN `claude_cli.plan_block`. That one lets a call through when nothing was read yet, and its ledger is
empty after every start of a bridge. With extra usage on in the operator's Claude account, a call past the plan's limit is
billed per token, and its own answer says so only afterwards. So a review needs a reading first, of every window the plan has.

WHICH WINDOWS. Both of USAGE_WINDOWS, unless the operator said on the login's profile that its plan has no five-hour one
(`five_hour_limit: false` in profiles.json): then the weekly one alone. Only that statement decides. A reading without the
window is no sign of a plan without it: a window that has reset, or that the client did not report, is missing the same way.
And a five-hour reading that is there overrides the statement, as it does for AUTO (`launch_pick.py`).

TWO READINGS, EITHER CAN REFUSE. The ledger holds what the last headless call on the profile was told. The rack's usage
store holds what the profile's sessions report (`usage.py` `highest`). A window at PLAN_STOP_UTILIZATION in either is
`plan_window`, however old: inside one window usage only rises. A window that neither knows, or knows only from a reading
older than PLAN_READING_MAX_AGE_SECONDS, is `plan_unknown`.

WHAT IT CANNOT DO. The last call before the stop can still end past it, and Claude used elsewhere since the reading is not in
it. Switching extra usage off in the Claude account is the sure way, and the only one.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from tldrack.claude_cli import PLAN_STOP_UTILIZATION, PlanLedger, plan_block
from tldrack.usage import USAGE_WINDOWS

#: How old a reading may be and still say there is room. A fifth of the shorter window: long enough that an operator at
#: work on the account always has one, short enough that what was used elsewhere since is a small part of the plan.
PLAN_READING_MAX_AGE_SECONDS = 60 * 60

#: What the operator said of one profile's plan: False is "no five-hour window", None is nothing said.
FiveHourLimit = Callable[[str], bool | None]

#: One profile's `{window: {used_percentage, resets_at}, age_seconds}`, or None: `UsageLimitsStore.highest`.
Usage = Callable[[str], Mapping[str, Any] | None]


@dataclass(frozen=True)
class PlanRoom:
    """`reason` is None when there is room. `said` is the reading that decided, for a person."""

    reason: str | None
    said: str
    #: The windows at their stop, and the part used of each; empty when something else decided.
    full: tuple[tuple[str, float], ...] = ()


@dataclass(frozen=True)
class _Reading:
    source: str
    age: float
    #: The part used of each window that has not reset, from 0.
    used: Mapping[str, float]

    def said(self, names: tuple[str, ...]) -> str:
        shown = ", ".join(f"{name} {self.used[name] * 100:.0f}%" for name in names)
        return f"{shown} from {self.source}, {self.age / 60:.0f} min old"


def nothing_said(_account: str) -> bool | None:
    return None


#: How full each window may be before a review waits.
REVIEW_STOPS = dict.fromkeys(USAGE_WINDOWS, PLAN_STOP_UTILIZATION)


def plan_room(
    account: str,
    plans: PlanLedger,
    usage: Usage,
    now: float,
    five_hour_limit: FiveHourLimit = nothing_said,
    stops: Mapping[str, float] = REVIEW_STOPS,
) -> PlanRoom:
    readings = [reading for reading in (_of_ledger(account, plans, now), _of_usage(usage(account))) if reading is not None]
    for reading in readings:
        full = tuple(name for name, used in reading.used.items() if used >= stops[name])
        if full:
            return PlanRoom("plan_window", reading.said(full), tuple((name, reading.used[name]) for name in full))
    blocked = plan_block(plans.get(account), now)
    if blocked is not None:
        return PlanRoom("plan_window", f"{blocked}, from the last call on it")
    fresh = [reading for reading in readings if 0 <= reading.age <= PLAN_READING_MAX_AGE_SECONDS]
    needed: tuple[str, ...] = USAGE_WINDOWS
    if not any("five_hour" in reading.used for reading in readings) and five_hour_limit(account) is False:
        needed = ("seven_day",)
    known = [reading for reading in fresh if all(name in reading.used for name in needed)]
    if known:
        return PlanRoom(None, min(known, key=lambda reading: reading.age).said(needed))
    old = "; ".join(reading.said(tuple(reading.used)) for reading in readings if reading.used)
    wanted = "both windows" if needed == USAGE_WINDOWS else "seven_day"
    return PlanRoom(
        "plan_unknown", f"no reading of {wanted} from the last {PLAN_READING_MAX_AGE_SECONDS // 60} min ({old or 'none'})"
    )


def _of_ledger(account: str, plans: PlanLedger, now: float) -> _Reading | None:
    plan, at = plans.get(account), plans.read_at(account)
    if plan is None or at is None:
        return None
    windows = {name: plan.get(name) or {} for name in USAGE_WINDOWS}
    return _Reading(
        "the last call on it",
        now - at,
        _live({name: (one.get("utilization"), one.get("resets_at")) for name, one in windows.items()}, now),
    )


def _of_usage(view: Mapping[str, Any] | None) -> _Reading | None:
    if view is None:
        return None
    used = {name: view[name]["used_percentage"] / 100 for name in USAGE_WINDOWS if name in view}
    return _Reading(
        "its sessions in the rack", view["age_seconds"], {name: part for name, part in used.items() if math.isfinite(part)}
    )


def _live(windows: Mapping[str, tuple[Any, Any]], now: float) -> dict[str, float]:
    """The windows whose use is a number and still counts: a window that has reset is not known any more."""
    return {
        name: float(used)
        for name, (used, resets_at) in windows.items()
        if isinstance(used, (int, float)) and math.isfinite(used) and (resets_at is None or resets_at > now)
    }
