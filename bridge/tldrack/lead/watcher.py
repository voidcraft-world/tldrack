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

── LIVE CHILDREN ──────────────────────────────────────────────────────────────
`stopped` says a worker ended its work without a report or a question. A worker that ended its TURN
with a test running in the background has not, and its row says so: `background` is the bridge's
word for a turn that is over with work children or background agents still live (agent_index.py
§ BACKGROUND WORK), so it counts as working here exactly as `busy` does. What the row cannot promise
is that every sample says it: a Stop hook can land before the arbiter's upgrade, a test runner can
restart its child between two reads, and Claude starts a turn of its own a moment after a job
reports back. A `stopped` on such a sample wakes the lead to chase a worker that is still working.

So the watcher keeps a latch, persisted with the other facts and scoped to the worker's lineage (a
respawn or a stranger on the name never inherits it). It is set while the row is working. It is
consumed once the row has read `free` for `IDLE_SETTLE_SECONDS` without a break: any other sample
(working, a prompt, `unknown` after a bridge restart) starts the wait again. Then `stopped` fires, once, only if the step is still a working one,
no question is open, and the worker made no report (`REPORT_STAGES`) since the latch was set
(`active_stage`, its stage then). A report or a question consumes the latch silently: the worker did
what it was told. The arbiter's half, never reading an unread process table as zero children:
state_arbiter.py rule 7.

A background job can outlast even the settle, with the same turn reading free, background, free.
Keep the turn end already announced to the lead. Only an identical, known end on the same lineage
can suppress a repeat. A busy sample or a new tell is independent evidence of work and rearms it.

One case need not wait for the children: the last call of a confirmed turn was refused by policy.
Wake the lead as `blocked` once for that turn without touching the live job or worker state. A later
settle of the same turn needs no second wake. No command or refusal text reaches the run.

The same settle ends a turn the lead's own tell started, and that is `tell_done`. A step already
`ready`, `published` or `reported` gets no `stopped`, so a lead that told such a worker to fix one
thing and armed `lead wait` heard nothing when the fix was done: the worker's turn ended in silence and
the run sat at a dead end until somebody looked. So when the latch settles on such a step, the newest
tell the typist delivered to this worker's lineage (`told`, read from the tells store: lead/tells.py)
after the latch was last consumed (`settled_at`) fires `tell_done` once, with its T-id, unless the
worker reported (`ready`, `blocked`) or asked since that tell landed (`answered_at`: the store's
`reported_at`, or a report this watcher raised itself) or has a question open: each of those already
wakes. A delivered tell also SETS the latch, because its delivery is proof
a turn started, and a turn short enough to end between two ticks would otherwise never latch. A
working step keeps `stopped` and never also gets `tell_done`. A tell that never arrived (expired,
dropped, superseded) fires nothing here: `undelivered` covers it. `told_announced`, `settled_at` and
`answered_at` are persisted with the other facts, so a restart neither replays the event nor loses it; an
`observed` written before they existed counts every earlier tell as heard. `told` itself never wakes:
the lead sent it, and would wake itself on every tell.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from tldrack.pane_typist import CODEX_UPDATE_MENU, TYPED_UNSEEN, UNSUBMITTED

TICK_SECONDS = 5.0
#: A worker that has not appeared this long after its spawn claim failed to start.
SPAWN_GRACE_SECONDS = 600.0
WORKING = ("busy", "background")
#: Row states that prove a turn ran (`attention`: a question or a permission prompt is a turn too).
TURN_STATES = ("busy", "background", "attention")
#: Alive, idle and never started this long after first seen: the lead is told (the module's note).
NEVER_STARTED_SECONDS = 120.0
#: Stages that are a report to the lead; `research`, `implement` and `validate` are progress only.
REPORT_STAGES = ("ready", "blocked", "failed")
#: A latched worker reads idle this long, without a break, before `stopped` (§ LIVE CHILDREN): two ticks.
IDLE_SETTLE_SECONDS = 10.0
#: Steps past their work, where a settled turn the lead's tell started is `tell_done`, never `stopped` (§ LIVE CHILDREN).
TOLD_STATES = ("ready", "published", "reported")
#: The events that say the worker answered its lead in a turn: a report or a question (§ LIVE CHILDREN).
ANSWER_EVENTS = ("ready", "blocked", "asked")
#: The typist's holds for a line it typed that has not left the input (pane_typist.py § SUBMITTED).
BRIEF_TYPED_HOLDS = (UNSUBMITTED, TYPED_UNSEEN)


def brief_typed(hold: str | None) -> bool:
    """Is a waiting brief with this typist hold typed into the input and not submitted? Pure."""
    return hold in BRIEF_TYPED_HOLDS


def worker_facts(
    row: Mapping[str, Any] | None,
    worker: Mapping[str, Any],
    *,
    brief_hold: str | None = None,
    told: Mapping[str, Any] | None = None,
    reported_at: float | None = None,
    turn_end: float | None = None,
    last_tool_denied: bool = False,
) -> dict:
    """`brief_hold`: the typist's hold on this step's waiting brief, None when none waits. `told`: the newest
    tell delivered to this worker's lineage, `{id, at}`, None when none was; `reported_at`: when the step's
    newest `ANSWER_EVENTS` event was recorded (§ LIVE CHILDREN)."""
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
        "told": {"id": int(told["id"]), "at": float(told["at"])} if told else None,
        "reported_at": reported_at,
        "turn_end": turn_end,
        "last_tool_denied": last_tool_denied,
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
    no_checks = ci == "none" and facts["pr_state"] in (None, "open")
    changed = (ci, facts["ci_head"]) != (prev.get("ci"), prev.get("ci_head"))
    if facts["pr_url"] and changed and (ci in ("passing", "failing") or no_checks):
        events.append(("ci", {"ci": ci}))
    if facts["pr_state"] == "merged" and prev.get("pr_state") != "merged":
        events.append(("merged", {"pr": facts["pr_url"]}))

    prev_live = prev.get("worker_live")
    if prev_live and not live and state not in ("closed", "abandoned"):
        events.append(("gone", {}))
    # § LIVE CHILDREN, second paragraph: the newest delivered tell this settle has not consumed yet.
    settled_at = prev.get("settled_at", now)
    announced = prev.get("told_announced")
    told = facts.get("told")
    unheard_tell = told if told and told["at"] > settled_at and told["id"] != announced else None
    # When the worker last answered its lead: the store's newest report or question, or a report this watcher raised,
    # which the store only shows from the next tick.
    said = [at for at in (facts.get("reported_at"), prev.get("answered_at")) if at is not None]
    said += [now] if any(kind in ANSWER_EVENTS for kind, _ in events) else []
    answered_at = max(said, default=None)
    latch = _latch(prev, facts, live, now, armed=unheard_tell is not None)
    # A passing CI wake can land while NEXT is blocked on a busy worker. Wake once more when the same
    # check result becomes actionable. A new result, a closed PR or a lost worker cancels the reminder.
    waiting_for_free = (
        state == "published"
        and live
        and bool(facts["pr_url"])
        and facts["pr_state"] in (None, "open")
        and ci in ("passing", "none")
        and (facts["worker_state"] in WORKING if changed else bool(prev.get("waiting_for_free")))
    )
    stopped_turn = prev.get("stopped_turn")
    if not live or facts["worker_lineage"] != prev.get("worker_lineage") or facts["worker_state"] == "busy" or unheard_tell:
        stopped_turn = None
    turn_end = facts.get("turn_end")
    if (
        live
        and facts["worker_state"] == "background"
        and facts.get("last_tool_denied")
        and turn_end is not None
        and turn_end != stopped_turn
        and state in ("working", "reopened")
        and stage not in REPORT_STAGES
        and not open_question
        and (answered_at is None or answered_at < turn_end)
        and (not told or told["at"] <= turn_end)
    ):
        events.append(("blocked", {"permission_denied": True}))
        stopped_turn, answered_at = turn_end, now
        if unheard_tell:
            announced = unheard_tell["id"]
    if latch["settled"]:
        reported = stage in REPORT_STAGES and stage != latch["active_stage"]
        if state in ("working", "reopened") and not reported and not open_question:
            if stopped_turn is None or stopped_turn != facts.get("turn_end"):
                events.append(("stopped", {}))
                stopped_turn = facts.get("turn_end")
        elif unheard_tell and state in TOLD_STATES and not open_question:
            if answered_at is None or answered_at < unheard_tell["at"]:
                events.append(("tell_done", {"tell": f"T-{unheard_tell['id']}"}))
                announced = unheard_tell["id"]
        if waiting_for_free and not open_question and not events:
            events.append(("ci", {"ci": ci, "worker_free": True}))
        waiting_for_free = False
        latch.update(active=False, active_stage=None)
        settled_at = now
    del latch["settled"]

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
        hold = facts["brief_hold"]
        events.append(("never_started", {"hold": hold} if typed or hold == CODEX_UPDATE_MENU else {}))
    observed = {
        **facts,
        **latch,
        "worker_live": live,
        "started": started,
        "seen_at": seen_at,
        "never_started": never_started,
        "settled_at": settled_at,
        "stopped_turn": stopped_turn,
        "waiting_for_free": waiting_for_free,
        "told_announced": announced,
        "answered_at": answered_at,
    }
    if observed != dict(prev):
        updates["observed"] = observed
    return updates, events


def _latch(prev: Mapping[str, Any], facts: Mapping[str, Any], live: bool, now: float, *, armed: bool = False) -> dict:
    """§ LIVE CHILDREN: this tick's `active`, `active_stage` and `idle_since`, and whether the worker
    has `settled` (read `free` `IDLE_SETTLE_SECONDS` while latched). `armed`: a tell delivered since the
    last settle sets the latch as a working row does. Pure.

    An `observed` written before the latch existed has no `active`: a working row there latches, as
    the old busy → free rule read it."""
    if not live:
        return {"active": False, "active_stage": None, "idle_since": None, "settled": False}
    if prev.get("worker_lineage") == facts["worker_lineage"]:
        active = bool(prev.get("active", prev.get("worker_state") in WORKING))
        active_stage = prev.get("active_stage", prev.get("stage")) if active else None
        idle_since = prev.get("idle_since")
    else:
        active, active_stage, idle_since = False, None, None
    if facts["worker_state"] in WORKING:
        return {"active": True, "active_stage": active_stage if active else facts["stage"], "idle_since": None, "settled": False}
    if armed and not active:  # the settle is counted from the tell, never from the idle before it
        active, active_stage, idle_since = True, facts["stage"], None
    idle_since = (idle_since or now) if facts["worker_state"] == "free" else None
    settled = active and idle_since is not None and now - idle_since >= IDLE_SETTLE_SECONDS
    return {"active": active, "active_stage": active_stage, "idle_since": idle_since, "settled": settled}
