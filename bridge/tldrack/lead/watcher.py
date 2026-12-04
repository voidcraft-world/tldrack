"""The zero-token watcher: live facts in, step moves and events out. No model call, ever.

The service ticks every
`TICK_SECONDS` while a run is open (nothing at all while none is) and hands each unfinished step's
facts to `observe`, which compares them with the step's persisted `observed` facts. Persisting them
is what makes a bridge restart neither replay an event (the old facts are still known) nor lose one
(a transition that happened while the bridge was down still differs from what was stored).

Events fire on TRANSITIONS only, from a known earlier value: a step first seen already merged is
recorded, not announced twice. Nothing fires for a heartbeat, a busy worker, or a pending check.

ONE event is about something that did NOT happen: `never_started`. A worker that is alive and idle
`NEVER_STARTED_SECONDS` after it first appeared, and has never run a turn, lost its brief (2026-11-27:
one was typed into a shell's update prompt, others sat in the input with no Enter, and the watcher
said nothing because nothing changed). `started` latches on a FACT that a turn ran: the row is busy,
background or attention, the bridge saw it `prompted` (main.py § Prompted sessions: a turn that began
and ended between two ticks), or the worker reported a stage. Never on the absence of `fresh`: a new
row first appears from Claude's index before its SessionStart lands, so `fresh` false proved nothing,
and that clause latched every new worker started on sight (2026-12-02: 0 `never_started` in 199
spawns, and a brief sat unsent for 55 minutes). `started` is persisted with the other facts, so a
bridge restart, which forgets `prompted`, cannot turn a worker that worked into an alarm.

The typist's own word is the second witness: a brief it typed and still holds in the input
(`BRIEF_TYPED_HOLDS`) `NEVER_STARTED_SECONDS` after the worker appeared fires the event whatever
`started` says, with the hold in its detail, because only that hold says what is wrong. Either way
the event fires once per spawn.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from tldrack.pane_typist import TYPED_UNSEEN, UNSUBMITTED

TICK_SECONDS = 5.0
#: A worker that has not appeared this long after its spawn claim failed to start.
SPAWN_GRACE_SECONDS = 600.0
WORKING = ("busy", "background")
#: Row states that prove a turn ran (`attention`: a question or a permission prompt is a turn too).
TURN_STATES = ("busy", "background", "attention")
#: Alive, idle and never started this long after first seen: the lead is told (the module's note).
NEVER_STARTED_SECONDS = 120.0
#: The typist's holds for a line it typed that has not left the input (pane_typist.py § SUBMITTED).
BRIEF_TYPED_HOLDS = (UNSUBMITTED, TYPED_UNSEEN)


def brief_typed(hold: str | None) -> bool:
    """Is a waiting brief with this typist hold typed into the input and not submitted? Pure."""
    return hold in BRIEF_TYPED_HOLDS


def worker_facts(row: Mapping[str, Any] | None, worker: Mapping[str, Any], *, brief_hold: str | None = None) -> dict:
    """`brief_hold`: the typist's hold on this step's waiting brief, None when none waits."""
    lineage = (row or {}).get("lineage") or {}
    return {
        "worker_live": bool(row and row.get("live")),
        "worker_state": (row or {}).get("state") if row else None,
        "worker_lineage": lineage.get("id"),
        "worker_parent": lineage.get("parent_id"),
        "fresh": bool((row or {}).get("fresh")),
        "prompted": bool((row or {}).get("prompted")),
        "brief_hold": brief_hold,
        "stage": worker.get("stage"),
        "note": worker.get("note") or "",
        "head": worker.get("head"),
        "pr_url": worker.get("pr_url"),
        "ci": worker.get("ci"),
        "ci_head": worker.get("ci_head"),
        "pr_head": worker.get("pr_head"),
        "pr_state": worker.get("pr_state"),
    }


def observe(
    step: Mapping[str, Any],
    facts: Mapping[str, Any],
    *,
    run_identity: str,
    now: float,
    spawned_at: float | None,
    create_error: str | None,
    open_question: bool,
) -> tuple[dict, list[tuple[str, dict]]]:
    """(step field updates, events) for one step. Pure.

    `facts` comes from `worker_facts`; `step["observed"]` holds the previous ones."""
    prev: Mapping[str, Any] = step.get("observed") or {}
    state = step["state"]
    updates: dict[str, Any] = {}
    events: list[tuple[str, dict]] = []

    if state == "spawning":
        mine = facts["worker_live"] and facts["worker_parent"] == run_identity
        if mine:
            updates.update(state="working", worker_lineage=facts["worker_lineage"])
            state = "working"
        elif create_error:
            updates["state"] = "failed"
            events.append(("failed", {"error": create_error[:300]}))
            return {**updates, "observed": dict(facts)}, events
        elif spawned_at is not None and now - spawned_at > SPAWN_GRACE_SECONDS:
            updates["state"] = "failed"
            events.append(("failed", {"error": "the worker session never appeared"}))
            return {**updates, "observed": dict(facts)}, events
        else:
            return {}, []  # still being built: nothing to compare yet

    # A name taken by another agent is not our worker: judge the session facts as "gone".
    ours = facts["worker_live"] and (
        step.get("worker_lineage") in (None, facts["worker_lineage"]) or updates.get("worker_lineage") == facts["worker_lineage"]
    )
    live = bool(ours)

    stage, prev_stage = facts["stage"], prev.get("stage")
    if stage == "ready" and (prev_stage != "ready" or facts["head"] != prev.get("head")):
        if state in ("working", "reopened"):
            updates["state"] = state = "ready"
        events.append(("ready", {"head": (facts["head"] or "")[:12]}))
    if stage in ("blocked", "failed") and prev_stage != stage:
        events.append(("blocked", {"stage": stage, "note": facts["note"][:300]}))
    if facts["pr_url"] and not prev.get("pr_url"):
        if state == "ready":
            updates["state"] = state = "published"
        events.append(("pr", {"pr": facts["pr_url"]}))
    elif facts["pr_url"] and state == "ready" and facts["head"] and facts["head"] == facts.get("pr_head"):
        updates["state"] = state = "published"  # a follow-up head reached the open PR
    # `ci` is the word for the PR's CURRENT head (runs.py `ci_overlay`): a new head's result wakes even when the
    # word did not change. Why: lead/merge.py § CHECKS THAT NEVER STARTED.
    ci = facts["ci"]
    if ci in ("passing", "failing") and (ci, facts["ci_head"]) != (prev.get("ci"), prev.get("ci_head")) and facts["pr_url"]:
        events.append(("ci", {"ci": ci}))
    if facts["pr_state"] == "merged" and prev.get("pr_state") != "merged":
        events.append(("merged", {"pr": facts["pr_url"]}))

    prev_live, prev_state = prev.get("worker_live"), prev.get("worker_state")
    if prev_live and not live and state not in ("closed", "abandoned"):
        events.append(("gone", {}))
    elif (
        live
        and prev_state in WORKING
        and facts["worker_state"] == "free"
        and state in ("working", "reopened")
        and stage == prev_stage
        and not open_question
    ):
        events.append(("stopped", {}))

    turn_shown = facts["worker_state"] in TURN_STATES or bool(facts.get("prompted"))
    started = bool(prev.get("started")) or (live and turn_shown) or stage not in (None, "queued")
    seen_at = prev.get("seen_at") or (now if live else None)
    never_started = bool(prev.get("never_started"))
    typed = brief_typed(facts.get("brief_hold"))
    if (
        live
        and (typed or not started)
        and not never_started
        and state in ("working", "reopened")
        and seen_at is not None
        and now - seen_at > NEVER_STARTED_SECONDS
    ):
        never_started = True
        events.append(("never_started", {"hold": facts["brief_hold"]} if typed else {}))
    observed = {**facts, "worker_live": live, "started": started, "seen_at": seen_at, "never_started": never_started}
    if observed != dict(prev):
        updates["observed"] = observed
    return updates, events
