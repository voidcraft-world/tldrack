"""What reviews an operator allowed one LEAD run: the choice as it is asked for, and whether it may be bound to a run.

THE WIRE is `schemas/src/lead.ts` § REVIEWS A LEAD RUN MAY ASK FOR, which owns the shape, the limits and the why. The
constants below are its Python twin, pinned by `schemas/tests/twins.test.ts`; `clean_choice` and `choice_issue` replay
`schemas/tests/fixtures/lead-reviews.json`. Everything here is pure. What a bound choice may spend, and when: owned by
`lead/reviews.py` — see the note there.

THE APPROVAL IS A RECORD, `{plan_key, choice}`, and only `POST /lead/launch` with the decision secret makes one:

1. The launch holds the choice to the plan the bridge mirrors at that moment (`choice_issue`): the same copy, and steps
   that are still to be done. The copy's time is compared here and never again, because every tick of the plan moves it.
2. It is stored with the new lead's identity (`LeadRuns.note_lead`), never by session name or by parent. So nothing that
   lead starts inherits it, and a RESUME or an adoption, which carry a run's identity, find the run's own record.
3. The lead's first run takes it, once, when that run follows the same plan and can reach a target (`bind_issue`).
   Otherwise the run starts with no reviews, and its lead is told why: an approval for one plan is none for another.
   The run's own events keep that why, and `/lead/state` serves it (`reviews_unbound`), because the operator who chose the
   reviews is the one who must see that none will run. A lead that takes over a run instead of starting one is told the same.

A record never changes after that. rack_db.py holds both columns to it with a trigger.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping
from typing import Any

from tldrack.claude_cli import MAX_TURN_BUDGET_USD
from tldrack.plan_doc import PLAN_ID

Json = dict[str, Any]

LEAD_REVIEWS_MAX = 5
LEAD_REVIEW_WAIT_SECONDS = 300
LEAD_REVIEW_MODELS = ("opus",)

CHOICE_FIELDS = ("plan_version", "steps", "final", "model", "calls_max", "list_usd_max", "wait_seconds")


#: Why a lead that adopts a run brings it no reviews.
ADOPTED_RUN = "this run was started by another launch, and keeps what it was given then"


class ChoiceRefused(ValueError):
    """A choice that is not one of the wire. The message names a rule, and never quotes what was sent."""


def _need(holds: bool, message: str) -> None:
    if not holds:
        raise ChoiceRefused(message)


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _whole(value: object, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= high


def clean_choice(value: object) -> Json:
    """The choice of a request, or ChoiceRefused. Exactly the wire's fields: a verdict rule beside them is refused."""
    if not isinstance(value, dict) or set(value) != set(CHOICE_FIELDS):
        raise ChoiceRefused(f"reviews has exactly the fields {', '.join(CHOICE_FIELDS)}")
    steps, final, calls, price = value["steps"], value["final"], value["calls_max"], value["list_usd_max"]
    _need(_number(value["plan_version"]), "plan_version is the plan's synced_at")
    _need(isinstance(steps, list) and len(steps) <= LEAD_REVIEWS_MAX, f"steps is a list of at most {LEAD_REVIEWS_MAX} plan steps")
    _need(all(isinstance(step, str) and PLAN_ID.fullmatch(step) for step in steps), "steps holds ids of plan steps")
    _need(len(set(steps)) == len(steps), "a step is there twice")
    _need(isinstance(final, bool), "final is true or false")
    _need(isinstance(value["model"], str) and value["model"] in LEAD_REVIEW_MODELS, f"model is {' or '.join(LEAD_REVIEW_MODELS)}")
    _need(_whole(calls, LEAD_REVIEWS_MAX), f"calls_max is 1 to {LEAD_REVIEWS_MAX}")
    _need(_number(price) and 0 < price <= MAX_TURN_BUDGET_USD, f"list_usd_max is above 0 and at most {MAX_TURN_BUDGET_USD:g}")
    _need(_whole(value["wait_seconds"], LEAD_REVIEW_WAIT_SECONDS), f"wait_seconds is 1 to {LEAD_REVIEW_WAIT_SECONDS}")
    asked = len(steps) + final
    _need(asked > 0, "choose a step or the final review; leave the choice out for manual only")
    _need(asked <= calls, "calls_max covers every chosen step and the final review")
    return {**value, "steps": list(steps)}


def choice_issue(choice: Mapping[str, Any], mirrored: Mapping[str, Any]) -> str | None:
    """Why this choice does not fit the plan as the bridge mirrors it now, or None (`lead_review_choice_issue`)."""
    if choice["plan_version"] != mirrored["synced_at"]:
        return "the plan has changed since these reviews were chosen"
    states = {step["id"]: step["state"] for step in mirrored["plan"]["steps"]}
    for step in choice["steps"]:
        if step not in states:
            return f"the plan has no step {step}"
        if states[step] in ("done", "dropped"):
            return f"step {step} is {states[step]}: this run will not deliver it"
    return None


def bind_issue(
    approval: Mapping[str, Any], *, plan_key: str | None, frozen: Collection[str], reach: Collection[str] | None, had_run: bool
) -> str | None:
    """Why a starting run does not get its lead's approval, or None. `frozen` are the steps of the plan as the run starts
    with it, `reach` those inside the operator's boundary (None: all)."""
    choice = approval["choice"]
    if had_run:
        return "they were for the first run after that launch"
    if plan_key != approval["plan_key"]:
        return "they were chosen for another plan"
    gone = [step for step in choice["steps"] if step not in frozen]
    if gone:
        return f"the plan has no step {', '.join(gone)} any more"
    if reach is not None and not choice["final"] and not set(choice["steps"]) & set(reach):
        return "every chosen step is past this run's boundary"
    return None


def end_wait_words(run: Mapping[str, Any]) -> str | None:
    """What a lead must know before it ends a run that has a final review, or None. NEXT says it when the end is due, so a
    lead that lost its conversation hears it too."""
    choice = (run.get("reviews") or {}).get("choice") or {}
    if not choice.get("final"):
        return None
    minutes = math.ceil(choice["wait_seconds"] / 60)
    return f"the end waits up to {minutes} min for the run's final review, so run it as a background task"


def choice_words(choice: Mapping[str, Any]) -> str:
    """The choice in one phrase, for the lead that carries it."""
    steps = f"step{'s' if len(choice['steps']) > 1 else ''} {', '.join(choice['steps'])}" if choice["steps"] else ""
    return " and ".join(part for part in (steps, "the finished run" if choice["final"] else "") if part)
