"""Runs, steps, worker questions and events — the LEAD's memory, kept out of its conversation.

A lead may be compacted, killed or replaced at any point (lead/__init__.py owns the rule), so
everything a wake needs is here, in rack.sqlite, and `lead status` prints it. The store is also what
makes a confused or fresh lead safe: every verb is checked against the stored state (`spawn`
refuses a step that already has a worker, is closed or is parked), never against the lead's memory.

── THE STEP STATE MACHINE ────────────────────────────────────────────────────
    pending ─spawn→ spawning ─worker seen→ working ─ready→ ready ─PR→ published ─close→ closed
                                         └─(report) report→ reported ─close→ closed
    reported ─report again→ reported, the report revised (§ A SAVED REPORT)
    any live state ─contradicted assumption→ reopened ─tell / spawn --follow-up→ working / spawning
    spawning ─create failed→ failed ─spawn→ spawning          any ─abandon→ abandoned
    working ─its PR merged with no `ready`→ closed, and so may an `abandoned` step (close.py § DELIVERED BY HAND)
`closed` is not `landed`: a change step's plan tick waits for its merge proof (close.py § MERGE EVIDENCE).
`parked` is not a state: it is computed from the inbox (an open blocking decision links the step).

── EVENTS ────────────────────────────────────────────────────────────────────
`lead_events` is the run's history AND its wake queue. `wakes` says whether the event is worth waking
the lead for; `woken_at` is when a wake line covered it; `delivered_at` is when `lead status` showed it.
A wake is typed only for events not yet woken AND not yet delivered (the lead may have read them by
itself), so one event never costs two wakes. `wake_id` is the queued wake line that covers an event, and
`woken_at` is set only once that line is proved sent: lead/service.py § THE WAKE owns the cycle.
An event's `id` is also the run's cursor: ids only grow, so "after id N" is a total order a reader can resume
from. A lead's background `lead wait` reads by it and keeps its checkpoint in `lead_waits`, and never touches
`delivered_at`, which stays `lead status`'s alone: lead/service.py § THE BACKGROUND WAIT owns that path.

── THE MERGE SETTING ─────────────────────────────────────────────────────────
Whether a lead merges its own steps' pull requests is the operator's call, one value per lead: `auto`
(AUTO-MERGE) or `manual` (MANUAL-MERGE). It was a sentence in the lead skill, on the hard floor, and twice a
lead stopped a plan to wait for the operator to merge a reviewed, green PR (2026-12-01). So it is a setting
the operator can see and flip: a toggle on the lead's pane (index_patch.py), restated to the lead in every
prompt hook (brief.py `merge_line`), printed by `lead status` and read by NEXT.

- Stored in `lead_sessions` (rack_db.py V7), keyed by the lead's identity, so it exists from the LEAD launch,
  before `lead start`. A run reads its lead identity's value. RESUME re-notes that identity and `adopt`
  restamps the new session with it, so both keep the run's value.
- A new lead starts on the value the operator last set on any lead (`merge_set_at`); `manual` before they
  ever set one, and for every lead launched before V7.
- Under `auto` the BRIDGE merges, never the lead: `lead merge <step>` (service.py `verb_merge`) re-checks the
  setting, the PR and its checks itself (lead/merge.py), so the rule is code, not a sentence a lead is
  trusted to follow. Under `manual` it refuses.
- A merge the bridge made is stored on its step (`merged`) and overlaid on the worktree plugin's record
  (`merged_overlay`), so the steps after it are spawnable at once, not on the plugin's next PR poll.
- `merged` is a change step's merge proof, whoever merged it, and under AUTO-MERGE the close waits for it: owned
  by lead/close.py § MERGE EVIDENCE — see the note there.

── THE OPERATOR'S BOUNDARY ───────────────────────────────────────────────────
How far a run may go is the operator's call, said once when they hand the plan over: the whole plan, or
through a named wave ("do phase 1 and stop"). It lived only in the lead's conversation, so a lead that was
compacted, replaced or adopted lost it and scheduled the rest of the plan. So it is stored on the run
(`lead_runs.scope`, with `plan_waves` and `scope_asked` beside it), restated wherever a lead reads its run, and enforced here, in the store:

- `plan`: the whole plan. The lead may also add steps the plan does not name (a fix, a follow-on).
- `wave`: through wave N, resolved at the moment it is set against the plan's dependency depths
  (plan_doc.py `waves`, frozen with it as `plan_waves`) into the plan steps it authorizes. A run step that
  delivers a plan step (`plan_step`, else its title: lead/plan_link.py `plan_step_of`) must deliver one of
  those to be registered or spawned, follow-ups included. Work the plan does not name (a repair, a follow-on)
  is outside the plan, and that is an explicit, recorded choice, never a fallthrough: a fallthrough let a
  step added to the plan AFTER the run froze its copy register as "no plan step" and escape the wave. So:
  - a `--plan-step`, or a title that opens with an id shaped like the plan's ids (`plan_id_claim`), that is
    not in the frozen plan is refused: it names later work the operator never authorized;
  - a step that delivers no plan step registers only with `--outside-plan "why"`, stored on the step
    (`lead_steps.outside_plan`) and shown wherever the run is read (`outside_steps`);
  - a step already registered with no plan step when an answer set the wave (`before` on the scope) stays
    spawnable, unless it names one the frozen plan lacks (by `plan_step` or a plan-id-shaped title). Refusing it would deadlock the run inside its own wave: what waits on that repair could
    never start.
- `registered`: no more steps. The run finishes the steps it holds and registers none.
- None: unrecorded. A run started before the `scope` column existed never said, and a guess would be the bug this fixes. Its
  registered steps still spawn (its lead registered them while it knew), a new one is refused, and the bridge
  asks the operator in the inbox (service.py `_ask_scope`) once. Their answer sets the scope. Until then the
  question's assumption, "No more steps", is what the store enforces, so KEEP and a dismissal both mean
  exactly that.

A dismissal or KEEP NEVER widens. On a recorded scope (a lead's `lead scope --ask`) it keeps the scope and only
says so. Only a row this module's asker opened is the scope question: it carries `SCOPE_SOURCE`, a source
no lead verb can write, because the inbox merges a question into any open row with the same title and
detail, and a lead could otherwise pre-open that row with an assumption of its own for KEEP to apply.

`lead start` sets it (`--whole-plan`, the default when the operator named none, or `--through-wave N`). After
that only the operator moves it, through an answer to the run's scope question; a lead that needs more asks
with `lead scope --ask`. Resolved once and frozen, because the operator authorized that set of steps: a
dependency added to the plan later never moves a step across the line. The words people read: brief.py
`scope_words`.

── THE WORKER CEILING ────────────────────────────────────────────────────────
How many workers a lead may run at once is spend (accounts, tokens, CI minutes), so the operator sets its
CEILING, one value per lead, from the MAX WORKERS stepper beside the merge toggle on the lead's pane
(index_patch.py). Before it, only the lead's own shell could set the cap (`lead start --parallel`, `lead cap`).
The lead still picks its run's cap, `lead_runs.parallel_max`, at or below the ceiling: a plan whose waves are
two wide has no use for five workers.

- Stored in `lead_sessions` (rack_db.py V11) beside the merge setting, keyed and carried the same way. A new
  lead starts on the ceiling the operator last set on any lead (`ceiling_set_at`), `DEFAULT_PARALLEL` before.
- One invariant, `parallel_max <= ceiling`, kept at every write, so the spawn check, NEXT's room and the
  `caps:` line read `parallel_max` alone:
  - `start` with no cap takes the ceiling; one above it is clamped, and the run says `clamped_from`.
  - `set_cap` above the ceiling is refused: the lead asks the operator to raise it.
  - The operator LOWERING the ceiling below an open run's cap lowers the cap with it, in one transaction
    (a `cap` event). No worker is killed: new spawns wait, as for any lowered cap.
  - RAISING it leaves the run's cap where the lead set it. The lead reads the new ceiling in its next prompt
    hook (brief.py `ceiling_line`) and `lead cap`s up to it if the plan has the room.
- Set only through `POST /lead/ceiling`, behind the decision secret like the merge setting
  (main.py `OPERATOR_LEAD_VERBS`), so the lead's own shell cannot raise its own ceiling.

── A HELD RUN ────────────────────────────────────────────────────────────────
"Hold the run here" is the operator's call, said to the lead: stop advancing, for a review, the night, a
dependency outside the rack. Said only in the lead's conversation it was lost exactly like the boundary was: a
compacted or adopted lead read NEXT, which said spawn, merge or end, and did it; and the bridge's own wake and
LEAD STALLED kept prodding a lead, and paging the operator, about a run they had stopped on purpose. So the hold
is stored on the run (`lead_runs.hold`, `{at, by, reason}`, a rung of rack_db.py) by `lead hold --reason "…"` and
lifted by `lead resume --operator-said "…"`. Neither is RESUME or `adopt`, which change WHO leads a run and keep the
hold as it is: a run held before its lead's host died is still held under the lead that adopts it.

- Set and lifted atomically: each is one compare-and-set write with its event (`hold`, `hold_lifted`), so a second
  `lead hold` is refused with the first one's words, and two `lead resume`s lift it exactly once.
- Honoured ahead of everything else: `next_actions` answers one `held` line and nothing else, so no spawn, merge,
  close, answer or end is suggested; and the store refuses the three verbs that advance a run, `spawn` (inside
  `note_spawn`'s claim), `end` (inside `end`) and `merge` (service.py `verb_merge`, read again right before the
  `gh pr merge` is sent). A respawn reads it again right before it kills the worker it replaces, and claims the
  step for the successor in that same block, under the lock `lead hold` commits under, so a hold never leaves a
  worker killed with no successor. A spawn takes its step's own lock before that one, and `lead hold` takes no step
  lock at all, so the order stays the one service.py § A TELL WHILE ITS WORKER SPAWNS keeps (step, `_typing`, `_lock`).
  A refused spawn ends no attempt, so no tell bound to the step drops for it: neither service.py's `REPLACED` nor its `SPAWN_FAILED`.
- Every other verb still works, because none of them advances the run past where the operator stopped it, and the
  operator may still speak through the lead while it is held:
  - `close`: verifies and finishes work that is already done; it starts nothing, and a worker that finished
    should not sit idle all night.
  - `abandon`: ends a step; it only ever narrows the run.
  - `step add`: registers work, under the scope as ever; registering is not starting (spawn is refused).
  - `tell`: answers a worker in flight, or passes on the operator's words; a hold never silences a question. A tell
    to a step still spawning waits behind its brief as ever, and a kept one waits for as long as the hold does.
  - `escalate`: puts a decision in front of the operator, who is exactly who a held run waits on.
  - `cap`: the next spawn's room, which only matters after the resume.
  - `base`: where the run's pull requests will open (lead/base.py); it starts, merges and ends nothing.
  - `scope --ask`: asks the operator to move the boundary; only their answer moves it.
  - and the reads (`status`, `peek`, `question`, `receipt`), `drop` and `nudge`, which act on lines already sent.
- Nothing in flight is stopped or lost. A worker already running keeps running, the watcher keeps observing it,
  and its events and questions land in the store as ever; the operator's inbox answers still apply (`on_decision`).
  `lead status` shows all of it, under the held NEXT.
- The wake is suspended, not lost (service.py § THE WAKE, 0): no wake line is queued for a held run and an untyped
  one is taken back, the background `lead wait` hands over nothing and keeps blocking (service.py § THE
  BACKGROUND WAIT, 9), and no LEAD STALLED episode opens (an open one closes): nobody is late for a run the
  operator stopped. The events wait unwoken. `hold_lifted` WAKES, so the resume rearms from what is pending: one wake
  covers it and every event that waited, unless the resuming lead reads `lead status` first, and the stall
  clock starts at the resume, never at an event that waited out the hold.
- Only the operator lifts it, and the store keeps their words. A compacted or adopted lead that reads NEXT must not
  find a command that ends the hold, so nothing a lead reads while held names one: NEXT, `lead status`, every
  prompt and every refusal say "wait for the operator's own prompt". `lead resume` takes the operator's words as
  `--operator-said "…"` (required, like an `--outside-plan` reason) and stores them on `hold_lifted`, so a resume
  nobody asked for is on the record in the run's own history, quoted. The lead skill names the verb.
- The operator sees it: the lead's rack row carries `hold` (`hold_view`) and the rack draws HELD with its age and a
  count of what waits behind it (unheard events, worker questions and how many block, open decisions), on the same
  rows as LEAD STALLED: the live lead's row, and for a run no live session leads, its lead's ended row and ↺ rows
  (`/lead/state`'s `hold`, keyed by `lead_session`). Those rows age out (the ended list is capped, the closed list
  too), so the run's own entry draws it as well: the DECISIONS page lists every held run, with nothing else
  waiting or not, wherever its lead session went (`ui/src/decisions/decisions-model.ts`), and counts them in its
  title. A forgotten hold must never read as a quiet, healthy run.
- A hold never moves the boundary: the resumed run continues within the scope it had (§ THE OPERATOR'S BOUNDARY).
- Both verbs are the lead's, by its key, on its own run only (lead/keys.py `LEAD_VERBS`): the operator holds a run by
  telling its lead, as they bound it. There is no pane button yet. One would be an operator verb behind the decision
  secret, like the merge toggle (main.py `OPERATOR_LEAD_VERBS`), calling this module's `hold` and `lift_hold` with the
  operator as `by`; never a claim a pane name alone makes.
- Every door that hands a lead its run's news as work to do reads the hold first: NEXT, the wake and LEAD STALLED
  here, and any other added later.

── A SAVED REPORT ────────────────────────────────────────────────────────────
A report step's report is two things that must agree: the bridge's copy, `reports/<step>.md` under the run, and
the step row's `report_sha256`, which the close reads the copy against (service.py `_report_read`). `save_report`
once wrote the copy and THEN asked whether the step's state took a report. A worker that ran `lead report` a
second time had its new bytes written over the copy and the state change refused (`S1 is reported now`), so the
recorded hash described a file that was gone: the close answered "no saved report", a fresh report was refused,
and the run could not end (2026-12-17). So:

- The state is read first, in the transaction that records the hash. A refused report touches no file.
- The copy is replaced whole (a temporary file beside it, then `os.replace`), as the last act before the commit:
  a fault before it rolls the row back with the old copy still in place.
- A `reported` step takes a report again (`REPORTABLE`). That is a revision, as a change step's second `ready`
  on a new commit is: the hash moves with the copy and the lead is woken with `ready`, `revised`. It is also the
  way out of every fault left: whatever state a failed save leaves, the same `lead report` run again lands.
- The same bytes again, over a copy that already holds them, record nothing: one report never costs two wakes.
- A copy that stops matching its hash can now only be changed from outside the bridge. The close names that
  apart from a report never saved (close.py `stale_report`).

── A REPORT STEP'S STAGE ─────────────────────────────────────────────────────
A change step's stage is on its record in the run's task group, which exists to publish branches. A report step
publishes none, so it never joins that group, and a run of report steps alone has no group: its `lead progress`
was refused. So its stage is the step's own (`progress`, {stage, note}), and `stage_overlay` lays it over the
group's records, where every reader of a stage (the watcher, `lead status`, the respawn check) finds it. A saved
report ends it, as `ready` does a change step's, and a new spawn starts with none.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import os
import re
import secrets
import sqlite3
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, TypeGuard

from tldrack.inbox import InboxError, flat
from tldrack.lead.review_choice import ADOPTED_RUN, bind_issue, end_wait_words
from tldrack.lead.watcher import brief_typed
from tldrack.pane_typist import CODEX_UPDATE_MENU, FIRST_BRIEF_KIND, RACK_TAGS
from tldrack import plan_doc
from tldrack.plan_doc import PLAN_ID
from tldrack.rack_db import RackDb

RUN_ID_RE = re.compile(r"R\d{4}-[0-9a-f]{4}")
STEP_ID_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,15}")
#: A step's kind, as stored in rack.sqlite and sent on the wire: a `change` step delivers a branch, a PR or a
#: merge; a `report` step a write-up.
KINDS = ("change", "report")
#: Legacy (step 6.8): the kinds' tokens before 0.1.0. rack.sqlite is migrated (rack_db.py `_SCHEMA_V3`); a plan
#: or a CLI call one release behind still names them, and reads as the new kind.
LEGACY_KINDS = {"ship": "change", "scout": "report"}


def kind_token(value: object) -> str | None:
    """The kind `value` names (its legacy token too), or None for anything else."""
    if not isinstance(value, str):
        return None
    return value if value in KINDS else LEGACY_KINDS.get(value)


LANES = ("claude", "codex", "any")
STATES = ("pending", "spawning", "working", "ready", "published", "reported", "closed", "reopened", "failed", "abandoned")
#: A worker may be spawned (fresh or as a follow-up) only from these.
SPAWNABLE = {
    "pending": "fresh",
    "failed": "fresh",
    "reopened": "follow_up",
    "working": "follow_up",
    "ready": "follow_up",
    "published": "follow_up",
    "reported": "follow_up",
}
#: A report step takes `lead report` only from these; from `reported` it is a revision (§ A SAVED REPORT).
REPORTABLE = ("working", "reopened", "reported")
#: States whose work an answer can overturn.
REOPENABLE = ("working", "ready", "published", "reported", "closed")
FINAL = ("closed", "abandoned")
#: The two merge settings (§ THE MERGE SETTING). Their words for people: brief.py `MERGE_STATES`.
AUTO_MERGE, MANUAL_MERGE = "auto", "manual"
#: A worker's CI word for a PR with no check in a repository whose PRs get them: lead/merge.py § CHECKS THAT
#: NEVER STARTED. The bridge's own word, never sent where the schemas' CI enum is read (service.py `state_view`).
CI_NOT_STARTED = "not started"
_SHA = re.compile(r"[0-9a-f]{40}")
MERGE_MODES = (AUTO_MERGE, MANUAL_MERGE)
DEFAULT_MERGE = MANUAL_MERGE
DEFAULT_PARALLEL = 3
MAX_PARALLEL = plan_doc.MAX_PARALLEL
BASE_STEP_LIMIT = 64
#: The most ended runs `/lead/state` serves for their reviews (`ended_with_reviews`).
ENDED_SHOWN = 32
STEPS_PER_PLAN_STEP = 4
MAX_BRIEF = 12000
MAX_REPORT_BYTES = 512 * 1024
#: A worker's question, stored whole. `lead status` prints its first `QUESTION_SHOWN` characters and
#: `lead question Q-…` (or `status --json`) the rest: a question cut mid-sentence was answered wrong.
MAX_QUESTION = 8000
QUESTION_SHOWN = 600
#: A hold's reason, and a resume's: the operator's words as the lead relays them (§ A HELD RUN).
MAX_HOLD_REASON = 400
#: Events that wake the lead. `pr`, `spawned`, `due`, `route_wait`, `withdrawn`, a held assumption (`held`), the
#: lead's own `hold` and its own `told` do not. `tell_done`: owned by lead/watcher.py § LIVE CHILDREN — see the note there.
WAKING = frozenset(
    {
        "ready",
        "ci",
        "merged",
        "stopped",
        "tell_done",
        "blocked",
        "asked",
        "gone",
        "answered",
        "dismissed",
        "failed",
        "never_started",
        "undelivered",
        "scope",
        "scope_kept",
        "scope_unclear",
        "hold_lifted",
        "reviewed",
    }
)


class LeadError(InboxError):
    """A refused lead verb; `status` is the HTTP status."""


def valid_parallel(value: object) -> TypeGuard[int]:
    """A worker cap or ceiling: an int 1–`MAX_PARALLEL`, never a bool (JSON `true` is not 1 worker)."""
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= MAX_PARALLEL


def step_limit(run: Mapping[str, Any], mirrored_steps: int) -> int:
    """Allow room for repairs and retries. A plan can grow after start, but losing the mirror must
    never cost the run its original allowance. Only the frozen waves authorize work (§ THE OPERATOR'S BOUNDARY)."""
    plan_size = max(len(run.get("plan_waves") or {}), mirrored_steps)
    return max(BASE_STEP_LIMIT, STEPS_PER_PLAN_STEP * plan_size)


def spawn_cap(step_count: int) -> int:
    """Total worker spawns a run may make: one per step, one retry each, two spare. A looping lead
    hits this long before it hurts a subscription."""
    return 2 * step_count + 2


def new_run_id(now: float) -> str:
    return f"R{time.strftime('%m%d', time.localtime(now))}-{secrets.token_hex(2)}"


def branch_for(run_id: str, step_id: str) -> str:
    return f"lead/{run_id.lower()}-{step_id.lower()}"


def deps_met(step: Mapping[str, Any], steps: Mapping[str, Mapping[str, Any]], merged: set[str]) -> bool:
    """A change dependency must be MERGED (its code is on the run’s base for the next worker to branch from); a
    report dependency must be CLOSED (its report is saved)."""
    for dep in step["after"]:
        other = steps.get(dep)
        if other is None:
            return False
        if other["kind"] == "change" and dep not in merged:
            return False
        if other["kind"] == "report" and other["state"] != "closed":
            return False
    return True


# ── the operator's boundary (§ THE OPERATOR'S BOUNDARY) ──────────────────────

SCOPE_PLAN, SCOPE_WAVE, SCOPE_REGISTERED = "plan", "wave", "registered"
#: The inbox source of a scope question, and of nothing else: `lead escalate` writes `lead` (§ THE OPERATOR'S BOUNDARY).
SCOPE_SOURCE = "lead-scope"
SCOPE_KINDS = (SCOPE_PLAN, SCOPE_WAVE, SCOPE_REGISTERED)
#: The scope question's two fixed options, and its assumption: what the store enforces until it is answered.
WHOLE_PLAN, NO_MORE_STEPS = "Whole plan", "No more steps"
#: A wave option is "Through wave N"; the inbox takes at most six options, two of them fixed.
WAVE_OPTIONS = 4
_WAVE_ANSWER = re.compile(r"^(?:through\s+)?(?:wave\s*)?(\d{1,3})$")


def plan_waves_of(plan_text: str) -> dict[str, int]:
    """Each plan step's wave, when `plan_text` is a tldrack plan's data (what `lead start` sends for one), else {}:
    a Markdown or prose plan has no dependency depths, so no wave can bound it."""
    try:
        loaded = plan_doc.checked(json.loads(plan_text))
    except (ValueError, TypeError, RecursionError):
        return {}
    return plan_doc.waves(loaded)


def make_scope(
    kind: str,
    *,
    by: str,
    at: float,
    waves: Mapping[str, int],
    wave: object = None,
    registered: Iterable[str] = (),
    how: str | None = None,
) -> dict:
    """A scope record, resolved now: `{kind, by, at}`, plus `wave` and the `plan_steps` it authorizes for a
    bounded run, or the `steps` a `registered` run keeps. `by` is `start` or the inbox key that set it."""
    record: dict[str, Any] = {"kind": kind, "by": by, "at": at, **({"how": how} if how else {})}
    if kind == SCOPE_WAVE:
        if not waves:
            raise LeadError("only a tldrack plan has waves: this run's plan bounds by --whole-plan alone")
        top = max(waves.values())
        if isinstance(wave, bool) or not isinstance(wave, int) or not 1 <= wave <= top:
            raise LeadError(f"the plan's waves are 1–{top}")
        record.update(wave=wave, plan_steps=sorted((sid for sid, w in waves.items() if w <= wave), key=_plan_order(waves)))
    elif kind == SCOPE_REGISTERED:
        record["steps"] = list(registered)
    elif kind != SCOPE_PLAN:
        raise LeadError(f"scope is one of {', '.join(SCOPE_KINDS)}")
    return record


def _plan_order(waves: Mapping[str, int]) -> Callable[[str], tuple]:
    order = {sid: i for i, sid in enumerate(waves)}
    return lambda sid: (waves[sid], order[sid])


def scope_label(scope: Mapping[str, Any] | None) -> str:
    """A scope in the scope question's own words: the option that keeps it (an unrecorded one: no more steps)."""
    kind = (scope or {}).get("kind")
    if kind == SCOPE_PLAN:
        return WHOLE_PLAN
    if kind == SCOPE_WAVE:
        return f"Through wave {scope['wave']}"  # type: ignore[index]
    return NO_MORE_STEPS


def scope_answer(answer: object, *, by: str, at: float, waves: Mapping[str, int], registered: Iterable[str]) -> dict | None:
    """The scope an operator's answer to the scope question names, or None when it names none: an option's
    words, or typed text such as `through wave 2`, `wave 2` or `2`."""
    text = " ".join(str(answer or "").casefold().split())
    if text == WHOLE_PLAN.casefold():
        return make_scope(SCOPE_PLAN, by=by, at=at, waves=waves)
    if text == NO_MORE_STEPS.casefold():
        return make_scope(SCOPE_REGISTERED, by=by, at=at, waves=waves, registered=registered)
    match = _WAVE_ANSWER.fullmatch(text)
    if match is None:
        return None
    try:
        return make_scope(SCOPE_WAVE, by=by, at=at, waves=waves, wave=int(match.group(1)))
    except LeadError:
        return None


def scope_options(waves: Mapping[str, int], registered_waves: Iterable[int]) -> list[str]:
    """The scope question's buttons: the whole plan, up to `WAVE_OPTIONS` waves from the deepest one the run
    already reaches, and no more steps. The last wave is the whole plan, so it is not offered twice."""
    top = max(waves.values(), default=0)
    start = max([1, *registered_waves])
    bounded = [f"Through wave {n}" for n in range(start, top)][:WAVE_OPTIONS]
    return [WHOLE_PLAN, *bounded, NO_MORE_STEPS]


def plan_step_in(step: Mapping[str, Any], waves: Mapping[str, int]) -> str | None:
    """The plan step a run step (or a step about to be added) delivers, among the plan's frozen steps."""
    from tldrack.lead.plan_link import plan_step_of  # plan_link reads this module's kinds: imported at use

    return plan_step_of(step, {"steps": [{"id": sid} for sid in waves]})


def _shape(token: str) -> str:
    return re.sub(r"[A-Za-z]+", "a", re.sub(r"\d+", "9", token))


def plan_id_claim(title: object, waves: Mapping[str, int]) -> str | None:
    """The id a title opens with when it is shaped like the plan's own step ids (`3.2` beside `1.1`, `24.2`), whether
    or not the plan holds it, else None. A word such as `Fix` or a run step id such as `S7` claims no plan step."""
    from tldrack.lead.plan_link import leading_tokens  # plan_link reads this module's kinds: imported at use

    shapes = {_shape(sid) for sid in waves}
    tokens = leading_tokens(title)
    return next((t for t in tokens[1:] if re.search(r"\d", t) and _shape(t) in shapes), None)


def scope_refusal(run: Mapping[str, Any], step: Mapping[str, Any], *, adding: bool = False) -> str | None:
    """Why `step` is past the run's boundary, or None when the operator's scope allows it (§ THE OPERATOR'S
    BOUNDARY). `adding`: the step is being registered, which an unrecorded or `registered` scope refuses, and
    which under a wave holds a step to naming a plan step of the frozen plan or saying why it is outside it."""
    scope = run.get("scope")
    if scope is None:
        return "the operator's boundary for this run is not recorded" if adding else None
    kind = scope.get("kind")
    if kind == SCOPE_REGISTERED:
        if adding or step.get("step_id") not in scope.get("steps", ()):
            return "the operator said no more steps"
        return None
    if kind != SCOPE_WAVE:
        return None
    waves = run.get("plan_waves") or {}
    target, reason = plan_step_in(step, waves), step.get("outside_plan")
    named = step.get("plan_step")
    if adding and named is not None and named not in waves:
        return f"plan step {named} is not in the plan this run froze, so it is past the operator's boundary"
    if target is None:
        claim = plan_id_claim(step.get("title"), waves)
        if adding and claim is not None:
            return (
                f"its title names {claim}, which is not in the plan this run froze, so it is past the operator's "
                f"boundary. If it is not plan step {claim}, retitle it so it does not open with {claim}"
            )
        if reason or (not adding and step.get("step_id") in scope.get("before", ())):
            return None  # outside the plan, said so (`outside_steps`)
        if not adding:
            # Registered already (under a wider scope), so neither flag can reach it any more.
            named = step.get("plan_step") or claim
            what = f"plan step {named}, which is not in the plan this run froze" if named else "no plan step"
            return (
                f"it delivers {what}, so it is past the operator's boundary (through wave {scope['wave']}): "
                f"abandon it (`lead abandon {step.get('step_id')}`), or ask the operator to move the boundary "
                '(`lead scope --ask "why"`)'
            )
        return (
            "it delivers no plan step of the plan this run froze: name one with --plan-step, or, for work the plan "
            'does not name, add it with --outside-plan "why"'
        )
    if adding and reason:
        return f"it delivers plan step {target}, so it is not outside the plan: drop --outside-plan"
    if target not in scope.get("plan_steps", ()):
        return f"plan step {target} is wave {waves[target]}, past the operator's boundary (through wave {scope['wave']})"
    return None


#: What `outside_steps` says of a step that was registered with no plan step before the wave was set.
REGISTERED_BEFORE = "registered before the scope was recorded"


def outside_steps(run: Mapping[str, Any], steps: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """Under a wave scope, each run step allowed outside the plan, with why: its `--outside-plan` reason, or
    `REGISTERED_BEFORE`. In step order."""
    scope = run.get("scope") or {}
    if scope.get("kind") != SCOPE_WAVE:
        return {}
    waves, before = run.get("plan_waves") or {}, set(scope.get("before", ()))
    out: dict[str, str] = {}
    for s in steps:
        if plan_step_in(s, waves) is None and (s.get("outside_plan") or s["step_id"] in before):
            out[s["step_id"]] = s.get("outside_plan") or REGISTERED_BEFORE
    return out


def _run_row(r: sqlite3.Row) -> dict:
    out = dict(r)
    for key in ("scope", "plan_waves", "hold", "reviews"):
        if isinstance(out.get(key), str):
            out[key] = json.loads(out[key])
    return out


def _row(r: sqlite3.Row) -> dict:
    out = dict(r)
    if "after" in out:
        out["after"] = json.loads(out["after"] or "[]")
    if "observed" in out:
        out["observed"] = json.loads(out["observed"] or "{}")
    if out.get("close_facts"):
        out["close_facts"] = json.loads(out["close_facts"])
    if out.get("merged"):
        out["merged"] = json.loads(out["merged"])
    if out.get("progress"):
        out["progress"] = json.loads(out["progress"])
    if "detail" in out and isinstance(out["detail"], str) and out["detail"].startswith("{"):
        out["detail"] = json.loads(out["detail"])
    return out


def _holds(path: Path, data: bytes) -> bool:
    try:
        return path.read_bytes() == data
    except OSError:
        return False


def _replace_file(path: Path, data: bytes) -> None:
    """Swap `path` for `data` whole, or raise with the old file untouched. The temporary file sits beside it:
    `os.replace` is atomic only within one filesystem."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


class FirstSpawn(Protocol):
    """Who hears that a step is claimed for its first worker, inside that claim's transaction, so before the worker exists.

    Each part runs in a savepoint of its own (`LeadRuns._aside`): one that raises is undone alone, and the spawn goes on as
    if nobody had listened. A part uses the connection it is given and opens no other: the claim holds the write lock. The
    step is as it was before the claim. A respawn and a follow-up are not said.

    THERE MAY BE SEVERAL, and none of them learns of another. A fault of one costs only its own row, wherever it stands in
    the order. SQLite answers a few faults, a full disk above all, by undoing the whole transaction, and then what every
    listener wrote is gone: the claim is made again and each is told again, one that failed by its next part.
    """

    def chosen(self, conn: sqlite3.Connection, run: Mapping[str, Any], step: Mapping[str, Any]) -> None:
        """The step is claimed."""

    def missed(self, conn: sqlite3.Connection, run: Mapping[str, Any], step: Mapping[str, Any]) -> None:
        """`chosen` failed, and what it wrote is undone."""


#: What a lead's lines to its worker start with: whoever was sent one was a worker.
WORKER_TAG = RACK_TAGS[1]


@dataclass(frozen=True)
class RunRoles:
    """What a session is, or ever was, to a LEAD run, for a question that the watcher's own roles cannot answer
    (lead/service.py `role_of`): those are up to a tick old, and forget a worker once its step or its run is over, while the
    worker still knows what it was told. `LeadRuns.run_roles` reads it whole.

    `workers` has every lineage that a step names, and every one that a lead's line was pinned to: a respawn takes the
    first worker's lineage off the step, and its brief still has it. `unproven` is a step's worker between its spawn and the
    tick that proves it, as (session, its lead's lineage), which is how `observe` will know it (lead/watcher.py)."""

    leads: frozenset[str]
    workers: frozenset[str]
    unproven: frozenset[tuple[str, str]]
    held: frozenset[str]

    def is_lead(self, lineage: str) -> bool:
        return lineage in self.leads

    def is_held(self, lineage: str) -> bool:
        """Is the open run that this lineage leads on hold (§ A HELD RUN)?"""
        return lineage in self.held

    def is_worker(self, session: str, lineage: str, parent: str | None = None) -> bool:
        """Is this a run's worker, now or once, or did one start it?"""
        if lineage in self.workers:
            return True
        return parent is not None and (parent in self.workers or (session, parent) in self.unproven)


class LeadRuns:
    def __init__(
        self,
        db: RackDb,
        *,
        clock: Callable[[], float] = time.time,
        first_spawn: Sequence[FirstSpawn] = (),
        before_spawn: Callable[[Mapping[str, Any], Mapping[str, Any]], None] | None = None,
    ) -> None:
        """`before_spawn` is told of a step that is about to be claimed for its first worker, before the claim's transaction:
        the place for work that must not hold the write lock. The claim may still be refused."""
        self.db = db
        self._clock = clock
        self.first_spawn = first_spawn
        self.before_spawn = before_spawn
        #: Notified on every event written: a blocked `lead wait` reads again (lead/service.py § THE BACKGROUND
        #: WAIT). A hint only: an event written inside a longer transaction is notified before its commit, so a
        #: waiter also reads again on its own short timeout.
        self.arrived = threading.Condition()

    # ── lead sessions ─────────────────────────────────────────────────────────

    def note_lead(
        self,
        identity: str,
        session: str,
        profile: str | None,
        *,
        reviews: Mapping[str, Any] | None = None,
    ) -> None:
        """A LEAD launch (or a RESUME, which re-notes its run's identity and keeps its merge setting). A new
        lead starts on the merge setting the operator last set on any lead (§ THE MERGE SETTING). `reviews` is
        the operator's approval (lead/review_choice.py), written with a new identity and at no other time."""
        approval = json.dumps(reviews) if reviews is not None else None
        with self.db.write() as conn:
            conn.execute(
                "INSERT INTO lead_sessions (identity, session, profile, launched_at, merge, reviews) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(identity) DO UPDATE SET session = excluded.session, "
                "profile = excluded.profile",
                (identity, session, profile, self._clock(), self._last_merge(conn), approval),
            )

    def approved_reviews(self, identity: str) -> dict | None:
        """The reviews this lead was launched with (lead/review_choice.py), or None: manual only."""
        with self.db.read() as conn:
            return self._approval(conn, identity)

    @staticmethod
    def _approval(conn: sqlite3.Connection, identity: str) -> dict | None:
        row = conn.execute("SELECT reviews FROM lead_sessions WHERE identity = ?", (identity,)).fetchone()
        return json.loads(row["reviews"]) if row is not None and row["reviews"] is not None else None

    def unused_reviews(self, identity: str) -> str | None:
        """What to say of the reviews this lead was launched with when it adopts a run instead of starting its first, or
        None: it was launched with none, or a run of its own had them."""
        with self.db.read() as conn:
            if self._approval(conn, identity) is None:
                return None
            had_run = conn.execute("SELECT 1 FROM lead_runs WHERE lead_identity = ?", (identity,)).fetchone()
        return ADOPTED_RUN if had_run is None else None

    def reviews_unbound(self, run_id: str) -> str | None:
        """Why the reviews the operator chose at the launch of this run's lead were not given to it, or None. The newest
        event that says so: its start, or an adoption (lead/review_choice.py)."""
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT detail FROM lead_events WHERE run_id = ? AND kind IN ('started', 'resumed') ORDER BY id DESC", (run_id,)
            ).fetchall()
        return next((why for row in rows if (why := json.loads(row["detail"]).get("reviews_unbound"))), None)

    def ended_with_reviews(self) -> list[dict]:
        """Of each plan document, the newest ended run whose lead was launched with reviews, bound to it or not: newest
        first, with `reviews_unbound` read in. The final review is over only as its run ends, so an open run never shows it."""
        sql = (
            "SELECT * FROM lead_runs AS run WHERE state = 'ended' AND plan_path IS NOT NULL AND (reviews IS NOT NULL OR EXISTS"
            " (SELECT 1 FROM lead_events WHERE run_id = run.id AND kind IN ('started', 'resumed')"
            " AND instr(detail, '\"reviews_unbound\"'))) ORDER BY ended_at DESC"
        )
        with self.db.read() as conn:
            found = [_run_row(row) for row in conn.execute(sql)]
        newest: dict[str, dict] = {}
        for run in found:
            newest.setdefault(run["plan_path"], run)
        return [{**run, "reviews_unbound": self.reviews_unbound(run["id"])} for run in list(newest.values())[:ENDED_SHOWN]]

    @staticmethod
    def _last_merge(conn: sqlite3.Connection) -> str:
        row = conn.execute(
            "SELECT merge FROM lead_sessions WHERE merge_set_at IS NOT NULL ORDER BY merge_set_at DESC LIMIT 1"
        ).fetchone()
        return row["merge"] if row is not None and row["merge"] in MERGE_MODES else DEFAULT_MERGE

    def merge_mode(self, identity: str | None) -> str:
        """The merge setting of the lead with this identity: `auto` or `manual`. An identity with no row (no
        launch was ever noted for it) is `manual`: nothing ever said it may merge."""
        if not identity:
            return DEFAULT_MERGE
        with self.db.read() as conn:
            row = conn.execute("SELECT merge FROM lead_sessions WHERE identity = ?", (identity,)).fetchone()
        return row["merge"] if row is not None and row["merge"] in MERGE_MODES else DEFAULT_MERGE

    def set_merge_mode(self, identity: str, session: str, mode: object) -> str:
        """The operator's flip. It also becomes the default for the next lead launched."""
        if mode not in MERGE_MODES:
            raise LeadError(f"merge is one of {', '.join(MERGE_MODES)}")
        with self.db.write() as conn:
            # Strictly after every earlier flip, so "the last value set" never ties on a coarse clock.
            latest = conn.execute("SELECT MAX(merge_set_at) FROM lead_sessions").fetchone()[0]
            at = max(self._clock(), (latest or 0.0) + 0.001)
            conn.execute(
                "INSERT INTO lead_sessions (identity, session, profile, launched_at, merge, merge_set_at) "
                "VALUES (?, ?, NULL, ?, ?, ?) ON CONFLICT(identity) DO UPDATE "
                "SET merge = excluded.merge, merge_set_at = excluded.merge_set_at",
                (identity, session, self._clock(), mode, at),
            )
        return str(mode)

    @staticmethod
    def _last_ceiling(conn: sqlite3.Connection) -> int:
        row = conn.execute(
            "SELECT ceiling FROM lead_sessions WHERE ceiling_set_at IS NOT NULL ORDER BY ceiling_set_at DESC LIMIT 1"
        ).fetchone()
        return row["ceiling"] if row is not None and valid_parallel(row["ceiling"]) else DEFAULT_PARALLEL

    @classmethod
    def _ceiling_in(cls, conn: sqlite3.Connection, identity: str | None) -> int:
        """§ THE WORKER CEILING: this lead's own value, else the last the operator set on any lead, else 3."""
        if identity:
            row = conn.execute("SELECT ceiling FROM lead_sessions WHERE identity = ?", (identity,)).fetchone()
            if row is not None and valid_parallel(row["ceiling"]):
                return int(row["ceiling"])
        return cls._last_ceiling(conn)

    def ceiling(self, identity: str | None) -> int:
        with self.db.read() as conn:
            return self._ceiling_in(conn, identity)

    def set_ceiling(self, identity: str, session: str, ceiling: object) -> dict:
        """The operator's stepper (§ THE WORKER CEILING). Lowering it below the open run's cap lowers that cap in
        the same transaction. Returns `{ceiling, run, lowered_from}`."""
        if not valid_parallel(ceiling):
            raise LeadError(f"the ceiling must be 1–{MAX_PARALLEL}")
        lowered: tuple[str, int] | None = None
        with self.db.write() as conn:
            latest = conn.execute("SELECT MAX(ceiling_set_at) FROM lead_sessions").fetchone()[0]
            at = max(self._clock(), (latest or 0.0) + 0.001)  # a strict order, as set_merge_mode's
            conn.execute(
                "INSERT INTO lead_sessions (identity, session, profile, launched_at, merge, ceiling, ceiling_set_at) "
                "VALUES (?, ?, NULL, ?, ?, ?, ?) ON CONFLICT(identity) DO UPDATE "
                "SET ceiling = excluded.ceiling, ceiling_set_at = excluded.ceiling_set_at",
                (identity, session, self._clock(), self._last_merge(conn), ceiling, at),
            )
            run = conn.execute(
                "SELECT id, parallel_max FROM lead_runs WHERE state = 'open' AND lead_identity = ?", (identity,)
            ).fetchone()
            if run is not None and run["parallel_max"] > ceiling:
                lowered = (run["id"], run["parallel_max"])
                conn.execute("UPDATE lead_runs SET parallel_max = ? WHERE id = ?", (ceiling, run["id"]))
                self._event(conn, run["id"], "cap", None, {"from": run["parallel_max"], "to": ceiling, "by": "ceiling"})
        return {
            "ceiling": ceiling,
            "run": run["id"] if run is not None else None,
            "lowered_from": lowered[1] if lowered else None,
        }

    @staticmethod
    def _identities(conn: sqlite3.Connection) -> set[str]:
        launched = {r[0] for r in conn.execute("SELECT identity FROM lead_sessions")}
        running = {r[0] for r in conn.execute("SELECT lead_identity FROM lead_runs WHERE state = 'open'")}
        return launched | running

    def lead_identities(self) -> set[str]:
        """Every lineage id that is a lead: launched as one, or leading an open run."""
        with self.db.read() as conn:
            return self._identities(conn)

    def run_roles(self) -> RunRoles:
        """Who leads, who works or ever worked for a run, and whose run is held, as the store has it NOW (`RunRoles`)."""
        with self.db.read() as conn:
            conn.execute("BEGIN")  # one moment of the store, or a worker proven between two reads is in neither
            leads = self._identities(conn)
            workers = {r[0] for r in conn.execute("SELECT worker_lineage FROM lead_steps WHERE worker_lineage IS NOT NULL")}
            workers |= {
                r[0]
                for r in conn.execute(
                    "SELECT lineage FROM typed_queue WHERE lineage IS NOT NULL AND kind IN (?, ?) AND substr(text, 1, ?) = ?",
                    (FIRST_BRIEF_KIND, "tell", len(WORKER_TAG), WORKER_TAG),
                )
            }
            unproven = {
                (r[0], r[1])
                for r in conn.execute(
                    "SELECT s.worker_session, r.lead_identity FROM lead_steps s JOIN lead_runs r ON r.id = s.run_id "
                    "WHERE s.worker_session IS NOT NULL AND s.worker_lineage IS NULL"
                )
            }
            held = {r[0] for r in conn.execute("SELECT lead_identity FROM lead_runs WHERE state = 'open' AND hold IS NOT NULL")}
            conn.execute("COMMIT")
        return RunRoles(frozenset(leads), frozenset(workers), frozenset(unproven), frozenset(held))

    # ── runs ──────────────────────────────────────────────────────────────────

    def start(
        self,
        *,
        lead_identity: str,
        lead_session: str,
        profile: str | None,
        title: object,
        plan_path: str | None,
        plan_text: str,
        run_dir: Callable[[str], Path],
        parallel_max: object = None,
        lead_model: str | None = None,
        worker_model: str | None = None,
        repo: str | None = None,
        base: str = "main",
        through_wave: object = None,
        whole_plan: bool = False,
        plan_key: str | None = None,
    ) -> dict:
        """A new run. Its boundary (§ THE OPERATOR'S BOUNDARY) is `through_wave`, or the whole plan: said with
        `whole_plan`, else recorded as the default because the operator named none. `plan_key` is the mirrored plan it
        follows: with it the run takes the reviews its lead was launched with, or answers `reviews_unbound`, why not
        (lead/review_choice.py)."""
        name = flat(title, 200)
        if not name:
            raise LeadError("a run needs a title")
        if not plan_text.strip():
            raise LeadError("the plan is empty")
        if parallel_max is not None and not valid_parallel(parallel_max):
            raise LeadError(f"parallel must be 1–{MAX_PARALLEL}")
        now = self._clock()
        waves = plan_waves_of(plan_text)
        if through_wave is not None and whole_plan:
            raise LeadError("say one boundary: --whole-plan or --through-wave N")
        if through_wave is not None:
            scope = make_scope(SCOPE_WAVE, by="start", at=now, waves=waves, wave=through_wave)
        else:
            scope = make_scope(SCOPE_PLAN, by="start", at=now, waves=waves, how=None if whole_plan else "default")
        clamped_from: int | None = None
        with self.db.write() as conn:
            busy = conn.execute(
                "SELECT id FROM lead_runs WHERE state = 'open' AND lead_identity = ?", (lead_identity,)
            ).fetchone()
            if busy is not None:
                raise LeadError(f"this lead already runs {busy[0]}; end it first", 409)
            # § THE WORKER CEILING: no cap means the ceiling; one above it is clamped, and the answer says so.
            ceiling = self._ceiling_in(conn, lead_identity)
            if parallel_max is None:
                parallel_max = ceiling
            elif isinstance(parallel_max, int) and parallel_max > ceiling:
                clamped_from, parallel_max = parallel_max, ceiling
            approval, unbound = self._approval(conn, lead_identity), None
            if approval is not None:
                had_run = conn.execute("SELECT 1 FROM lead_runs WHERE lead_identity = ?", (lead_identity,)).fetchone()
                reach = scope.get("plan_steps") if scope["kind"] == SCOPE_WAVE else None
                unbound = bind_issue(approval, plan_key=plan_key, frozen=waves, reach=reach, had_run=had_run is not None)
            reviews = approval if unbound is None else None
            run_id = new_run_id(now)
            while conn.execute("SELECT 1 FROM lead_runs WHERE id = ?", (run_id,)).fetchone():
                run_id = new_run_id(now)
            folder = run_dir(run_id)
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            copy = folder / "plan.md"
            copy.write_text(plan_text, encoding="utf-8")
            digest = hashlib.sha256(plan_text.encode()).hexdigest()
            conn.execute(
                "INSERT INTO lead_runs (id, title, plan_path, plan_sha256, lead_identity, lead_session, profile, "
                "parallel_max, spawn_cap, state, created_at, lead_model, worker_model, repo, base, scope, plan_waves, reviews) "
                "VALUES (?,?,?,?,?,?,?,?,?, 'open', ?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    name,
                    plan_path or str(copy),
                    digest,
                    lead_identity,
                    lead_session,
                    profile,
                    parallel_max,
                    spawn_cap(0),
                    now,
                    lead_model,
                    worker_model,
                    repo,
                    base,
                    json.dumps(scope),
                    json.dumps(waves),
                    json.dumps(reviews) if reviews is not None else None,
                ),
            )
            started = {
                "plan": plan_path or str(copy),
                "sha256": digest[:12],
                "scope": scope,
                **({"repo": repo} if repo else {}),
                **({"reviews": reviews["choice"]} if reviews is not None else {}),
                **({"reviews_unbound": unbound} if unbound is not None else {}),
            }
            self._event(conn, run_id, "started", None, started)
        more = {"clamped_from": clamped_from, "reviews_unbound": unbound}
        return {**self.run(run_id), **{name: value for name, value in more.items() if value is not None}}

    def run(self, run_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM lead_runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise LeadError("no such run", 404)
        return _run_row(row)

    def runs(self, *, open_only: bool = True) -> list[dict]:
        sql = "SELECT * FROM lead_runs" + (" WHERE state = 'open'" if open_only else "") + " ORDER BY created_at DESC"
        with self.db.read() as conn:
            return [_run_row(r) for r in conn.execute(sql)]

    def run_for_lead(self, identity: str) -> dict | None:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM lead_runs WHERE state = 'open' AND lead_identity = ?", (identity,)).fetchone()
        return _run_row(row) if row is not None else None

    def last_ended(self, identities: Iterable[str]) -> dict[str, str]:
        """Of each of these leads that has ended a run, the id of the one it ended last."""
        asked = sorted(identities)
        if not asked:
            return {}
        sql = (
            f"SELECT lead_identity, id FROM lead_runs WHERE state = 'ended' AND lead_identity IN ({', '.join('?' * len(asked))})"
            " ORDER BY ended_at, created_at, rowid"
        )
        with self.db.read() as conn:
            return {row["lead_identity"]: row["id"] for row in conn.execute(sql, asked)}

    def set_cap(self, run_id: str, parallel_max: object) -> dict:
        """Change a run's live-worker cap, at or below its lead's ceiling (§ THE WORKER CEILING). Lowering it below the
        number of live workers kills nobody: it only holds new spawns (`next_actions`, `verb_spawn`) until enough
        have closed."""
        if not valid_parallel(parallel_max):
            raise LeadError(f"the cap must be 1–{MAX_PARALLEL}")
        with self.db.write() as conn:
            row = conn.execute("SELECT parallel_max, state, lead_identity FROM lead_runs WHERE id = ?", (run_id,)).fetchone()
            if row is None or row["state"] != "open":
                raise LeadError("only an open run's worker cap can change", 404)
            ceiling = self._ceiling_in(conn, row["lead_identity"])
            if parallel_max > ceiling:
                raise LeadError(
                    f"the operator's ceiling is {ceiling} workers: ask them to raise it (MAX WORKERS on your pane)", 409
                )
            if row["parallel_max"] != parallel_max:
                conn.execute("UPDATE lead_runs SET parallel_max = ? WHERE id = ?", (parallel_max, run_id))
                self._event(conn, run_id, "cap", None, {"from": row["parallel_max"], "to": parallel_max})
        return self.run(run_id)

    def set_base(self, run_id: str, base: str) -> dict:
        """Move an open run's base. Whether it may move is asked before: owned by lead/base.py — see the note there."""
        with self.db.write() as conn:
            row = conn.execute("SELECT base, state FROM lead_runs WHERE id = ?", (run_id,)).fetchone()
            if row is None or row["state"] != "open":
                raise LeadError("only an open run's base can change", 404)
            if row["base"] != base:
                conn.execute("UPDATE lead_runs SET base = ? WHERE id = ?", (base, run_id))
                self._event(conn, run_id, "base", None, {"from": row["base"], "to": base})
        return self.run(run_id)

    def note_plan_waves(self, run_id: str, waves: Mapping[str, int]) -> dict:
        """A run with no `plan_waves` yet (started before the column existed) learns them once, from its own frozen copy (service.py `_plan_waves`)."""
        with self.db.write() as conn:
            conn.execute(
                "UPDATE lead_runs SET plan_waves = ? WHERE id = ? AND plan_waves IS NULL", (json.dumps(dict(waves)), run_id)
            )
        return self.run(run_id)

    def note_scope_asked(self, run_id: str, key: str) -> None:
        """The inbox question whose answer sets this run's scope (§ THE OPERATOR'S BOUNDARY)."""
        with self.db.write() as conn:
            conn.execute("UPDATE lead_runs SET scope_asked = ? WHERE id = ?", (key, run_id))
            self._event(conn, run_id, "scope_asked", None, {"decision": key})

    def set_run(self, run_id: str, **fields: Any) -> None:
        allowed = {"lead_session", "group_id", "start_sha", "profile", "lead_identity"}
        if not fields or not set(fields) <= allowed:
            raise ValueError(f"unknown run fields: {set(fields) - allowed}")
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self.db.write() as conn:
            conn.execute(f"UPDATE lead_runs SET {sets} WHERE id = ?", (*fields.values(), run_id))

    @staticmethod
    def _end_refusal(conn: sqlite3.Connection, run_id: str) -> LeadError | None:
        row = conn.execute("SELECT state, hold FROM lead_runs WHERE id = ?", (run_id,)).fetchone()
        if row is None or row["state"] != "open":
            return LeadError("no open run by that id", 404)
        if row["hold"] is not None:
            return LeadError(f"{run_id} is not ended: {held_refusal(json.loads(row['hold']))}", 409)
        sql = "SELECT step_id FROM lead_steps WHERE run_id = ? AND state NOT IN ('closed', 'abandoned')"
        live = [r["step_id"] for r in conn.execute(sql, (run_id,))]
        return LeadError(f"close or abandon {', '.join(live)} first", 409) if live else None

    def may_end(self, run_id: str) -> bool:
        """Whether `end` would end this run now: asked before its final review, so an end that is refused spends nothing."""
        with self.db.read() as conn:
            return self._end_refusal(conn, run_id) is None

    def end(self, run_id: str, report: object, *, lead_name: str | None = None) -> dict:
        with self.db.write() as conn:
            refusal = self._end_refusal(conn, run_id)
            if refusal is not None:
                raise refusal
            conn.execute(
                "UPDATE lead_runs SET state = 'ended', ended_at = ?, report = ? WHERE id = ?",
                (self._clock(), flat(report, 4000) or None, run_id),
            )
            # The same session can lead another run under a new rack label tomorrow.
            self._event(conn, run_id, "ended", None, {"lead_name": lead_name} if lead_name else {})
        return self.run(run_id)

    # ── the hold (§ A HELD RUN) ───────────────────────────────────────────────

    def hold(self, run_id: str, *, by: object, reason: object) -> dict:
        """Hold an open run, in one compare-and-set write with its `hold` event. A run already held is refused with
        the hold that stands, never overwritten: the first reason is the operator's, and stays."""
        why = flat(reason, MAX_HOLD_REASON)
        if not why:
            raise LeadError('say why the run is held, in the operator\'s words: `lead hold --reason "…"`')
        record = {"at": self._clock(), "by": flat(by, 200) or None, "reason": why}
        with self.db.write() as conn:
            row = conn.execute("SELECT state, hold FROM lead_runs WHERE id = ?", (run_id,)).fetchone()
            if row is None or row["state"] != "open":
                raise LeadError("no open run by that id", 404)
            if row["hold"] is not None:
                raise LeadError(f"{run_id} is already {hold_words(json.loads(row['hold']))}", 409)
            conn.execute("UPDATE lead_runs SET hold = ? WHERE id = ? AND hold IS NULL", (json.dumps(record), run_id))
            live = [
                r["step_id"]
                for r in conn.execute(
                    "SELECT step_id FROM lead_steps WHERE run_id = ? AND state IN ('spawning', 'working', 'reopened') "
                    "ORDER BY ord",
                    (run_id,),
                )
            ]
            self._event(conn, run_id, "hold", None, {**record, "in_flight": live})
        return self.run(run_id)

    def lift_hold(self, run_id: str, *, by: object, operator_said: object) -> dict:
        """Lift a run's hold, in one compare-and-set write with its `hold_lifted` event, which keeps the operator's
        words and wakes the lead: the resume rearms from what waited (§ A HELD RUN). Returns the run, with `lifted`:
        the hold that ended."""
        said = flat(operator_said, MAX_HOLD_REASON)
        if not said:
            raise LeadError(
                'only the operator lifts a hold: quote their own prompt, `lead resume --operator-said "…"`. With no such '
                "prompt, the run stays held"
            )
        with self.db.write() as conn:
            row = conn.execute("SELECT state, hold FROM lead_runs WHERE id = ?", (run_id,)).fetchone()
            if row is None or row["state"] != "open":
                raise LeadError("no open run by that id", 404)
            if row["hold"] is None:
                raise LeadError(f"{run_id} is not held: nothing to resume", 409)
            lifted = json.loads(row["hold"])
            conn.execute("UPDATE lead_runs SET hold = NULL WHERE id = ? AND hold IS NOT NULL", (run_id,))
            waited = conn.execute(
                "SELECT COUNT(*) FROM lead_events WHERE run_id = ? AND wakes = 1 AND woken_at IS NULL AND delivered_at IS NULL",
                (run_id,),
            ).fetchone()[0]
            detail = {"by": flat(by, 200) or None, "operator_said": said, "held_at": lifted.get("at"), "waiting": waited}
            self._event(conn, run_id, "hold_lifted", None, detail)
        return {**self.run(run_id), "lifted": lifted, "waiting": waited}

    # ── steps ─────────────────────────────────────────────────────────────────

    def add_step(
        self,
        run_id: str,
        *,
        step_id: object,
        title: object,
        brief: object,
        kind: object = "change",
        lane: object = "claude",
        after: Iterable[str] = (),
        plan_step: object = None,
        outside_plan: object = None,
        mirrored_steps: int = 0,
    ) -> dict:
        if not isinstance(step_id, str) or not STEP_ID_RE.fullmatch(step_id):
            raise LeadError("a step id is a short token such as S1")
        kind = kind_token(kind)
        if kind is None:
            raise LeadError("kind must be change or report")
        if lane not in LANES:
            raise LeadError("lane must be claude, codex or any")
        name = flat(title, 200)
        text = brief.strip() if isinstance(brief, str) else ""
        if not name or not text:
            raise LeadError("a step needs a title and a brief")
        if len(text) > MAX_BRIEF:
            raise LeadError(f"a brief is at most {MAX_BRIEF} characters; point at the plan for the rest")
        deps = list(dict.fromkeys(after))
        # The plan step this step delivers (lead/plan_link.py). Shape only: the bridge does not hold the plan file.
        if plan_step is not None and (not isinstance(plan_step, str) or not PLAN_ID.fullmatch(plan_step)):
            raise LeadError("a plan step is an id from the plan, such as 24.2")
        # Why this step is work the plan does not name (§ THE OPERATOR'S BOUNDARY), or None.
        outside = flat(outside_plan, 200) or None
        if outside_plan is not None and outside is None:
            raise LeadError('say why the step is outside the plan: --outside-plan "…"')
        if outside is not None and plan_step is not None:
            raise LeadError("a step that names --plan-step is not outside the plan: give one or the other")
        with self.db.write() as conn:
            run = conn.execute("SELECT * FROM lead_runs WHERE id = ?", (run_id,)).fetchone()
            if run is None or run["state"] != "open":
                raise LeadError("no open run by that id", 404)
            known = {r[0] for r in conn.execute("SELECT step_id FROM lead_steps WHERE run_id = ?", (run_id,))}
            if step_id in known:
                raise LeadError(f"{step_id} already exists in {run_id}", 409)
            current = _run_row(run)
            limit = step_limit(current, mirrored_steps)
            if len(known) >= limit:
                raise LeadError(f"this run holds at most {limit} steps, including closed and abandoned steps")
            missing = [d for d in deps if d not in known]
            if missing:
                raise LeadError(f"after names unknown steps: {', '.join(missing)} (add them first)")
            candidate = {"step_id": step_id, "title": name, "plan_step": plan_step, "outside_plan": outside}
            why = scope_refusal(current, candidate, adding=True)
            if why is not None:
                raise LeadError(f"{step_id} is not registered: {why}", 403)
            conn.execute(
                "INSERT INTO lead_steps (run_id, step_id, ord, title, brief, kind, lane, after, state, plan_step, "
                "outside_plan) VALUES (?,?,?,?,?,?,?,?, 'pending', ?, ?)",
                (run_id, step_id, len(known), name, text, kind, lane, json.dumps(deps), plan_step, outside),
            )
            conn.execute("UPDATE lead_runs SET spawn_cap = ? WHERE id = ?", (spawn_cap(len(known) + 1), run_id))
        return self.step(run_id, step_id)

    def steps(self, run_id: str) -> list[dict]:
        with self.db.read() as conn:
            return [_row(r) for r in conn.execute("SELECT * FROM lead_steps WHERE run_id = ? ORDER BY ord", (run_id,))]

    def step(self, run_id: str, step_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM lead_steps WHERE run_id = ? AND step_id = ?", (run_id, step_id)).fetchone()
        if row is None:
            raise LeadError(f"no step {step_id} in {run_id}", 404)
        return _row(row)

    def worker_step(self, session: str, lineage: str | None = None) -> dict | None:
        """The open step this worker session works, joined by name AND (once known) lineage id."""
        with self.db.read() as conn:
            for row in conn.execute(
                "SELECT s.* FROM lead_steps s JOIN lead_runs r ON r.id = s.run_id "
                "WHERE r.state = 'open' AND s.worker_session = ? AND s.state NOT IN ('closed', 'abandoned')",
                (session,),
            ):
                if lineage is None or row["worker_lineage"] in (None, lineage):
                    return _row(row)
        return None

    def update_step(
        self,
        run_id: str,
        step_id: str,
        *,
        event: tuple[str, dict] | None = None,
        expect: Iterable[str] | None = None,
        **fields: Any,
    ) -> dict:
        """Compare-and-set on `state` when `expect` is given, so a stale caller cannot move a step
        another path already moved."""
        allowed = {
            "state",
            "branch",
            "worker_session",
            "worker_lineage",
            "profile",
            "attempts",
            "report_path",
            "report_sha256",
            "observed",
            "closed_at",
            "close_facts",
            "merged",
            "progress",
        }
        if not set(fields) <= allowed:
            raise ValueError(f"unknown step fields: {set(fields) - allowed}")
        as_json = ("observed", "close_facts", "merged", "progress")
        values = {k: json.dumps(v) if k in as_json and v is not None else v for k, v in fields.items()}
        with self.db.write() as conn:
            row = conn.execute("SELECT state FROM lead_steps WHERE run_id = ? AND step_id = ?", (run_id, step_id)).fetchone()
            if row is None:
                raise LeadError(f"no step {step_id} in {run_id}", 404)
            if expect is not None and row["state"] not in set(expect):
                raise LeadError(f"{step_id} is {row['state']} now", 409)
            if values:
                sets = ", ".join(f"{k} = ?" for k in values)
                conn.execute(
                    f"UPDATE lead_steps SET {sets} WHERE run_id = ? AND step_id = ?", (*values.values(), run_id, step_id)
                )
            if event is not None:
                self._event(conn, run_id, event[0], step_id, event[1])
        return self.step(run_id, step_id)

    def note_spawn(
        self,
        run_id: str,
        step_id: str,
        *,
        expect: Iterable[str],
        branch: str,
        session: str,
        profile: str,
        follow_up: bool,
        brief: str | None = None,
    ) -> dict:
        """Claim the spawn BEFORE the worker exists: the cap is spent and the step leaves its spawnable
        state in one transaction, so two quick `spawn` calls cannot both launch a worker. `first_spawn` hears of a
        step's first claim in that transaction, and none of its faults costs the claim (`FirstSpawn`). `brief` replaces
        the stored one with the claim, so `first_spawn` reads it too: owned by lead/plan_link.py — see the note there."""
        claim = functools.partial(
            self._claim_spawn,
            run_id,
            step_id,
            tuple(expect),
            branch=branch,
            session=session,
            profile=profile,
            follow_up=follow_up,
            brief=brief,
        )
        if self.before_spawn is not None:
            with contextlib.suppress(Exception):  # whatever went wrong, the worker still starts
                coming = self.step(run_id, step_id)
                if coming["attempts"] == 0:
                    self.before_spawn(self.run(run_id), coming if brief is None else {**coming, "brief": brief})
        with self.db.write() as conn:
            run, step = claim(conn)
            if step["attempts"] == 0:
                self._tell_first(conn, run, step, functools.partial(claim, conn))
        return self.step(run_id, step_id)

    def _tell_first(self, conn: sqlite3.Connection, run: dict, step: dict, claim: Callable[[], object]) -> None:
        """Have each listener hear of the claim (`FirstSpawn`). `claim` makes it again once a fault undid it too."""
        parts = [[hears.chosen, hears.missed] for hears in self.first_spawn]
        at = 0
        while at < len(parts):
            if not parts[at] or self._aside(conn, functools.partial(parts[at][0], conn, run, step)):
                at += 1
                continue
            del parts[at][0]
            if not conn.in_transaction:
                conn.execute("BEGIN IMMEDIATE")
                claim()
                at = 0

    @staticmethod
    def _aside(conn: sqlite3.Connection, part: Callable[[], None]) -> bool:
        """Whether `part` was done. What a failed one wrote is undone, and nothing else is, while the transaction lives."""
        conn.execute("SAVEPOINT aside")
        try:
            part()
            conn.execute("RELEASE aside")
        except Exception:  # noqa: BLE001 — whatever went wrong, the worker still starts
            if conn.in_transaction:
                conn.execute("ROLLBACK TO aside")
                conn.execute("RELEASE aside")
            return False
        return True

    def _claim_spawn(
        self,
        run_id: str,
        step_id: str,
        expect: tuple[str, ...],
        conn: sqlite3.Connection,
        *,
        branch: str,
        session: str,
        profile: str,
        follow_up: bool,
        brief: str | None,
    ) -> tuple[dict, dict]:
        """The claim itself. Returns the run and the step as they were before it, the step with its new brief."""
        if brief is not None:  # a refusal below undoes it with the rest
            conn.execute("UPDATE lead_steps SET brief = ? WHERE run_id = ? AND step_id = ?", (brief, run_id, step_id))
        run = conn.execute("SELECT * FROM lead_runs WHERE id = ?", (run_id,)).fetchone()
        row = conn.execute("SELECT * FROM lead_steps WHERE run_id = ? AND step_id = ?", (run_id, step_id)).fetchone()
        if run is None or row is None:
            raise LeadError("no such step", 404)
        if row["state"] not in expect:
            raise LeadError(f"{step_id} is {row['state']} now", 409)
        # Inside the claim: a `lead hold` may have landed since the service checked (§ A HELD RUN).
        if run["hold"] is not None:
            raise LeadError(f"{step_id} is not spawned: {held_refusal(json.loads(run['hold']))}", 409)
        # Again inside the claim: an answer may have moved the boundary since the service checked it.
        why = scope_refusal(_run_row(run), _row(row))
        if why is not None:
            spent = run["spawns"] >= run["spawn_cap"]
            also = f". Also: {run_id} has spent its {run['spawn_cap']} worker spawns" if spent else ""
            raise LeadError(f"{step_id} is not spawned: {why}{also}", 403)
        if run["spawns"] >= run["spawn_cap"]:
            raise LeadError(f"{run_id} has spent its {run['spawn_cap']} worker spawns; end or abandon steps", 429)
        conn.execute("UPDATE lead_runs SET spawns = spawns + 1 WHERE id = ?", (run_id,))
        conn.execute(
            "UPDATE lead_steps SET state = 'spawning', branch = ?, worker_session = ?, worker_lineage = NULL, "
            "profile = ?, attempts = attempts + 1, observed = '{}', progress = NULL, spawned_at = ? "
            "WHERE run_id = ? AND step_id = ?",
            (branch, session, profile, self._clock(), run_id, step_id),
        )
        self._event(conn, run_id, "spawned", step_id, {"session": session, "profile": profile, "follow_up": follow_up})
        return _run_row(run), _row(row)

    def save_report(self, run_id: str, step_id: str, text: str, folder: Path) -> dict:
        """Keep a report step's report: the copy and its hash move together or not at all (§ A SAVED REPORT)."""
        data = text.encode("utf-8")
        if not data.strip():
            raise LeadError("the report is empty")
        if len(data) > MAX_REPORT_BYTES:
            raise LeadError("the report is over 512 KiB")
        path = folder / f"{step_id}.md"
        digest = hashlib.sha256(data).hexdigest()
        with self.db.write() as conn:
            row = conn.execute(
                "SELECT state, report_sha256 FROM lead_steps WHERE run_id = ? AND step_id = ?", (run_id, step_id)
            ).fetchone()
            if row is None:
                raise LeadError(f"no step {step_id} in {run_id}", 404)
            if row["state"] not in REPORTABLE:
                raise LeadError(f"{step_id} is {row['state']} now", 409)
            revised = row["state"] == "reported"
            if not (revised and row["report_sha256"] == digest and _holds(path, data)):
                conn.execute(
                    "UPDATE lead_steps SET state = 'reported', report_path = ?, report_sha256 = ?, progress = NULL "
                    "WHERE run_id = ? AND step_id = ?",
                    (str(path), digest, run_id, step_id),
                )
                detail = {"report": path.name, "bytes": len(data), **({"revised": True} if revised else {})}
                self._event(conn, run_id, "ready", step_id, detail)
                _replace_file(path, data)  # last: nothing after it in this transaction can refuse
        self._notify()  # again, now that it is committed
        return self.step(run_id, step_id)

    # ── worker questions ────────────────────────────────────────────────────────

    def ask(self, run_id: str, step_id: str, session: str, text: object, *, blocking: bool, assumption: object = None) -> dict:
        question = flat(text, MAX_QUESTION)
        if not question:
            raise LeadError("a question needs text")
        assumed = None if blocking else flat(assumption, 400) or None
        if not blocking and assumed is None:
            raise LeadError("say what you are doing meanwhile (--assume), or mark it --blocking")
        qid = f"Q-{secrets.token_hex(3)}"
        with self.db.write() as conn:
            conn.execute(
                "INSERT INTO worker_questions VALUES (?,?,?,?,?,?,?,?, 'open', NULL, NULL, NULL)",
                (qid, run_id, step_id, session, question, int(blocking), assumed, self._clock()),
            )
            self._event(conn, run_id, "asked", step_id, {"question": qid, "blocking": blocking})
        return self.question(qid)

    def question(self, qid: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM worker_questions WHERE id = ?", (qid,)).fetchone()
        if row is None:
            raise LeadError("no such question", 404)
        return dict(row)

    def questions(self, run_id: str, *, open_only: bool = True) -> list[dict]:
        sql = "SELECT * FROM worker_questions WHERE run_id = ?" + (" AND state = 'open'" if open_only else "")
        with self.db.read() as conn:
            return [dict(r) for r in conn.execute(sql + " ORDER BY opened_at", (run_id,))]

    def settle_question(
        self, qid: str, *, state: str, resolution: str | None = None, source: str | None = None, decision_key: str | None = None
    ) -> dict:
        with self.db.write() as conn:
            row = conn.execute("SELECT state FROM worker_questions WHERE id = ?", (qid,)).fetchone()
            if row is None:
                raise LeadError("no such question", 404)
            if row["state"] != "open":
                raise LeadError(f"{qid} is already {row['state']}", 409)
            conn.execute(
                "UPDATE worker_questions SET state = ?, resolution = ?, source = ?, decision_key = ? WHERE id = ?",
                (state, resolution, source, decision_key, qid),
            )
        return self.question(qid)

    # ── events ────────────────────────────────────────────────────────────────

    def _event(self, conn: sqlite3.Connection, run_id: str, kind: str, step_id: str | None, detail: Mapping[str, Any]) -> None:
        conn.execute(
            "INSERT INTO lead_events (run_id, at, kind, step_id, detail, wakes) VALUES (?,?,?,?,?,?)",
            (run_id, self._clock(), kind, step_id, json.dumps(dict(detail)), int(kind in WAKING)),
        )
        self._notify()

    def _notify(self) -> None:
        with self.arrived:
            self.arrived.notify_all()

    def event(self, run_id: str, kind: str, step_id: str | None = None, detail: Mapping[str, Any] | None = None) -> None:
        with self.db.write() as conn:
            self._event(conn, run_id, kind, step_id, detail or {})
        self._notify()  # again, now that it is committed

    def unwoken(self, run_id: str) -> list[dict]:
        with self.db.read() as conn:
            return [
                _row(r)
                for r in conn.execute(
                    "SELECT * FROM lead_events WHERE run_id = ? AND wakes = 1 AND woken_at IS NULL "
                    "AND delivered_at IS NULL ORDER BY id",
                    (run_id,),
                )
            ]

    def mark_woken(self, ids: Iterable[int], at: float | None = None) -> None:
        now = self._clock() if at is None else at
        with self.db.write() as conn:
            conn.executemany("UPDATE lead_events SET woken_at = ? WHERE id = ?", [(now, i) for i in ids])

    def wake_cover(self, run_id: str) -> dict[int, list[dict]]:
        """Per wake line (its `typed_queue` id), the events it covers that are not woken yet, read in `lead
        status` or not, oldest first (lead/service.py § THE WAKE)."""
        out: dict[int, list[dict]] = {}
        with self.db.read() as conn:
            for r in conn.execute(
                "SELECT * FROM lead_events WHERE run_id = ? AND wakes = 1 AND woken_at IS NULL AND wake_id IS NOT NULL "
                "ORDER BY id",
                (run_id,),
            ):
                out.setdefault(int(r["wake_id"]), []).append(_row(r))
        return out

    def cover(self, ids: Iterable[int], wake_id: int | None) -> None:
        """Point these events at the wake line that carries them; None hands them back to the next one."""
        with self.db.write() as conn:
            conn.executemany("UPDATE lead_events SET wake_id = ? WHERE id = ? AND woken_at IS NULL", [(wake_id, i) for i in ids])

    def take_undelivered(self, run_id: str, *, before: Callable[[list[dict]], None] | None = None) -> list[dict]:
        """Every event `lead status` has not shown yet, marked shown. Each is printed once."""
        now = self._clock()
        with self.db.write() as conn:
            rows = [
                _row(r)
                for r in conn.execute(
                    "SELECT * FROM lead_events WHERE run_id = ? AND delivered_at IS NULL ORDER BY id", (run_id,)
                )
            ]
            if before is not None:
                before(rows)  # pure look at this exact batch, before status consumes it (lead/shadow.py)
            conn.execute("UPDATE lead_events SET delivered_at = ? WHERE run_id = ? AND delivered_at IS NULL", (now, run_id))
        return rows

    def last_answers(self, run_id: str, kinds: Iterable[str]) -> dict[str, float]:
        """Per step, when its newest event of `kinds` was recorded: one read per run, for the watcher's
        `reported_at` (lead/watcher.py § LIVE CHILDREN)."""
        kinds = tuple(kinds)
        with self.db.read() as conn:
            rows = conn.execute(
                f"SELECT step_id, MAX(at) AS at FROM lead_events WHERE run_id = ? AND step_id IS NOT NULL "
                f"AND kind IN ({','.join('?' * len(kinds))}) GROUP BY step_id",
                (run_id, *kinds),
            ).fetchall()
        return {row["step_id"]: row["at"] for row in rows}

    def last_event(self, run_id: str, step_id: str, kind: str) -> dict | None:
        """The newest event of `kind` for one step, however long the run's history: never a bounded scan."""
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM lead_events WHERE run_id = ? AND step_id = ? AND kind = ? ORDER BY id DESC LIMIT 1",
                (run_id, step_id, kind),
            ).fetchone()
        return _row(row) if row is not None else None

    # ── the background wait's cursor (lead/service.py § THE BACKGROUND WAIT) ──────

    def next_wake(self, run_id: str, after: int) -> dict | None:
        """The oldest event after `after` worth waking the lead for that no path has brought it yet: not shown by
        `lead status`, not woken by a wake line the pane proved sent. Reads only."""
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM lead_events WHERE run_id = ? AND id > ? AND wakes = 1 AND delivered_at IS NULL "
                "AND woken_at IS NULL ORDER BY id LIMIT 1",
                (run_id, after),
            ).fetchone()
        return _row(row) if row is not None else None

    def last_lift(self, run_id: str) -> dict | None:
        """The run's newest `hold_lifted` event, None when no hold was ever lifted (§ A HELD RUN). An event that
        waited out a hold is news from that moment on (service.py § THE BACKGROUND WAIT, 9). Reads only."""
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM lead_events WHERE run_id = ? AND kind = 'hold_lifted' ORDER BY id DESC LIMIT 1", (run_id,)
            ).fetchone()
        return _row(row) if row is not None else None

    def wait_cursor(self, run_id: str) -> int:
        """The run's harness checkpoint: the newest event a background wait handed off. 0 before the first."""
        with self.db.read() as conn:
            row = conn.execute("SELECT cursor FROM lead_waits WHERE run_id = ?", (run_id,)).fetchone()
        return int(row["cursor"]) if row is not None else 0

    def wait_ack(self, run_id: str, cursor: int) -> int | None:
        """A background wait handed event `cursor` to its harness: the checkpoint moves up to it, never down, and
        the lead is due to be seen awake (`lead_awake`). Idempotent, so a repeated or older ack changes nothing.
        None when `cursor` is no event of this run (nothing is stored); else the checkpoint now."""
        with self.db.write() as conn:
            if conn.execute("SELECT 1 FROM lead_events WHERE id = ? AND run_id = ?", (cursor, run_id)).fetchone() is None:
                return None
            row = conn.execute("SELECT cursor FROM lead_waits WHERE run_id = ?", (run_id,)).fetchone()
            if row is not None and int(row["cursor"]) >= cursor:
                return int(row["cursor"])
            conn.execute(
                "INSERT INTO lead_waits (run_id, cursor, acked_at, awake_due) VALUES (?, ?, ?, 1) "
                "ON CONFLICT(run_id) DO UPDATE SET cursor = excluded.cursor, acked_at = excluded.acked_at, awake_due = 1",
                (run_id, cursor, self._clock()),
            )
        return cursor

    def wait_record(self, run_id: str) -> dict | None:
        """The run's `lead_waits` row (`cursor`, `acked_at`, `awake_due`), or None before its first handoff."""
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM lead_waits WHERE run_id = ?", (run_id,)).fetchone()
        return dict(row) if row is not None else None

    def awake_due(self, run_id: str) -> bool:
        with self.db.read() as conn:
            row = conn.execute("SELECT awake_due FROM lead_waits WHERE run_id = ?", (run_id,)).fetchone()
        return bool(row is not None and row["awake_due"])

    def lead_awake(self, run_id: str) -> list[int]:
        """The lead acted after a handoff, so the events it was handed reached it: each one up to the checkpoint
        that no wake line carries and nothing woke or showed yet is woken now. Events a wake line covers are that
        line's to settle (lead/service.py § THE WAKE). Returns the ids it woke."""
        now = self._clock()
        with self.db.write() as conn:
            row = conn.execute("SELECT cursor, awake_due FROM lead_waits WHERE run_id = ?", (run_id,)).fetchone()
            if row is None or not row["awake_due"]:
                return []
            ids = [
                int(r["id"])
                for r in conn.execute(
                    "SELECT id FROM lead_events WHERE run_id = ? AND id <= ? AND wakes = 1 AND woken_at IS NULL "
                    "AND delivered_at IS NULL AND wake_id IS NULL",
                    (run_id, row["cursor"]),
                )
            ]
            conn.executemany("UPDATE lead_events SET woken_at = ? WHERE id = ?", [(now, i) for i in ids])
            conn.execute("UPDATE lead_waits SET awake_due = 0 WHERE run_id = ?", (run_id,))
        return ids

    def history(self, run_id: str, limit: int = 40) -> list[dict]:
        with self.db.read() as conn:
            rows = [
                _row(r)
                for r in conn.execute("SELECT * FROM lead_events WHERE run_id = ? ORDER BY id DESC LIMIT ?", (run_id, limit))
            ]
        return rows[::-1]

    # ── the inbox's answer, inside its transaction ────────────────────────────

    def on_decision(self, conn: sqlite3.Connection, decision: Mapping[str, Any], verb: str) -> dict | None:
        """inbox.py listener. A contradicted assumption reopens the work built on it; a blocking
        answer unparks; a dismissal hands the call back to the lead. A held assumption changes
        nothing and wakes nobody."""
        run_id = decision.get("run_id")
        if decision.get("source") == SCOPE_SOURCE and run_id:
            run = conn.execute("SELECT * FROM lead_runs WHERE id = ?", (run_id,)).fetchone()
            if run is not None and run["scope_asked"] == decision["key"]:
                return self._on_scope_decision(conn, _run_row(run), decision, verb)
            return None  # a scope question the run no longer waits on: nothing moves
        if decision.get("source") != "lead" or not run_id:
            return None
        steps = list(decision.get("steps") or ())
        detail = {
            "decision": decision["key"],
            "title": decision["title"],
            "answer": decision.get("answer"),
            "verb": verb,
            "steps": steps,
        }
        if verb == "dismiss":
            self._event(conn, run_id, "dismissed", None, detail)
            return {"reopened": []}
        reopened: list[str] = []
        if decision.get("contradicts") == 1:
            for step_id in steps:
                row = conn.execute("SELECT state FROM lead_steps WHERE run_id = ? AND step_id = ?", (run_id, step_id)).fetchone()
                if row is not None and row["state"] in REOPENABLE:
                    conn.execute("UPDATE lead_steps SET state = 'reopened' WHERE run_id = ? AND step_id = ?", (run_id, step_id))
                    reopened.append(step_id)
        detail["reopened"] = reopened
        if decision.get("blocking") or reopened or decision.get("contradicts") == 1:
            self._event(conn, run_id, "answered", None, detail)
        else:
            self._event(conn, run_id, "held", None, detail)  # the assumption held: recorded, no wake
        return {"reopened": reopened}

    def _on_scope_decision(
        self, conn: sqlite3.Connection, run: Mapping[str, Any], decision: Mapping[str, Any], verb: str
    ) -> dict:
        """The operator answered the run's scope question (§ THE OPERATOR'S BOUNDARY): their answer becomes the
        scope. KEEP or a dismissal never widens: a recorded scope is kept, an unrecorded one becomes the question's
        assumption, no more steps. An answer that names no boundary changes nothing and wakes the lead; the
        question is asked again, quoting it, the next time the run needs one."""
        key, run_id, current = decision["key"], run["id"], run.get("scope")
        waves, now = run.get("plan_waves") or {}, self._clock()
        held = verb == "dismiss" or decision.get("answer_kind") == "keep"
        if held and current is not None:
            self._event(conn, run_id, "scope_kept", None, {"decision": key, "verb": verb, "scope": current})
            return {"reopened": []}
        rows = [_row(r) for r in conn.execute("SELECT * FROM lead_steps WHERE run_id = ? ORDER BY ord", (run_id,))]
        registered = [r["step_id"] for r in rows]
        scope: dict | None
        if held:
            how = "dismissed" if verb == "dismiss" else None
            scope = make_scope(SCOPE_REGISTERED, by=key, at=now, waves=waves, registered=registered, how=how)
        else:
            scope = scope_answer(decision.get("answer"), by=key, at=now, waves=waves, registered=registered)
        if scope is None:
            self._event(conn, run_id, "scope_unclear", None, {"decision": key, "answer": decision.get("answer")})
            return {"reopened": []}
        if scope["kind"] == SCOPE_WAVE:
            # Registered with no plan step and no reason, before any wave said one was needed: still spawnable. A step
            # that NAMES a plan step the frozen plan lacks (by --plan-step or a plan-id-shaped title) is not one: it
            # is later plan work, past the wave like any other.
            scope["before"] = [
                r["step_id"]
                for r in rows
                if plan_step_in(r, waves) is None
                and not r.get("outside_plan")
                and r.get("plan_step") is None
                and plan_id_claim(r.get("title"), waves) is None
            ]
        conn.execute("UPDATE lead_runs SET scope = ? WHERE id = ?", (json.dumps(scope), run_id))
        self._event(conn, run_id, "scope", None, {"decision": key, "scope": scope})
        return {"reopened": [], "scope": scope}


# ── a held run (§ A HELD RUN) ─────────────────────────────────────────────────


def hold_words(hold: Mapping[str, Any]) -> str:
    """A hold as a lead reads it: since when, who set it and why."""
    at = hold.get("at")
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(at)) if isinstance(at, (int, float)) else "an unknown time"
    by = f" by {hold['by']}" if hold.get("by") else ""
    return f'held since {when}{by}: "{hold.get("reason") or ""}"'


def held_refusal(hold: Mapping[str, Any]) -> str:
    """Why a spawn, a merge or an end is refused on a held run. Never a command that lifts it (§ A HELD RUN)."""
    return f"the run is {hold_words(hold)}. Held: wait for the operator's own prompt, only their words lift it"


#: What a lead does while its run is held: NEXT's `held` line, `lead status` and every prompt (brief.py `hold_line`).
#: It names no command that ends the hold: only the operator's own prompt does (§ A HELD RUN).
HELD_TAIL = (
    "Held: wait for the operator's own prompt; only their words lift it. No spawn, merge or end meanwhile. "
    "End your turn with your background wait armed: it hands over nothing while the run is held, and the resume "
    "is your next wake."
)


def hold_view(hold: Mapping[str, Any], *, events: int, questions: int, blocking: int, decisions: int) -> dict:
    """The lead row's `hold` and `/lead/state`'s: the hold, and what waits behind it, so the operator's rack never
    shows a forgotten hold as a quiet run (§ A HELD RUN). Pure."""
    return {
        "at": hold.get("at"),
        "by": hold.get("by"),
        "reason": hold.get("reason") or "",
        "waiting": {"events": events, "questions": questions, "blocking": blocking, "decisions": decisions},
    }


def held_action(hold: Mapping[str, Any], *, in_flight: Iterable[str], questions: int) -> dict:
    """NEXT on a held run: this line alone (§ A HELD RUN). It names what is still moving, so a lead reads that
    nothing is lost, and the one verb that lifts it."""
    moving = list(in_flight)
    still = f" {', '.join(moving)} keep working; their events wait in this status." if moving else ""
    plural = questions != 1
    asked = f" {questions} worker question{'s' if plural else ''} wait{'' if plural else 's'} above." if questions else ""
    line = f"HELD: the run is {hold_words(hold)}. {HELD_TAIL}{still}{asked}"
    return {"verb": "held", "step": None, "why": "the operator's hold", "line": line}


def scope_hold(step_id: str, why: str) -> dict:
    """NEXT's line for a step past the operator's boundary: no spawn of the lead's, and the two ways out."""
    line = f'{step_id}: not yours to spawn, {why}. `tldrack lead abandon {step_id}`, or `tldrack lead scope --ask "…"`'
    return {"verb": "hold", "step": step_id, "why": "past the operator's boundary", "line": line}


def merged_overlay(steps: Iterable[Mapping[str, Any]], workers: Mapping[str, Mapping]) -> dict[str, dict]:
    """`workers` (branch → the worktree plugin's record) with every merge the BRIDGE made laid over it: such a
    step's PR reads merged at its recorded head at once, before the plugin's poll sees it (§ THE MERGE
    SETTING). Pure."""
    out = {branch: dict(worker) for branch, worker in workers.items()}
    for step in steps:
        record, branch = step.get("merged"), step.get("branch")
        if not record or not branch:
            continue
        worker = out.setdefault(branch, {"branch": branch})
        if worker.get("pr_state") != "merged":
            worker.update(pr_state="merged", pr_head=record.get("head"), pr_url=worker.get("pr_url") or record.get("url"))
    return out


def stage_overlay(steps: Iterable[Mapping[str, Any]], workers: Mapping[str, Mapping]) -> dict[str, dict]:
    """`workers` with the stage each report step's worker told laid over it (§ A REPORT STEP'S STAGE). Pure."""
    out = {branch: dict(worker) for branch, worker in workers.items()}
    for step in steps:
        if step["kind"] == "report" and step.get("branch") and step.get("progress"):
            out.setdefault(step["branch"], {"branch": step["branch"]}).update(step["progress"])
    return out


def ci_overlay(workers: Mapping[str, Mapping], repo_checks: Callable[[str], bool | None]) -> dict[str, dict]:
    """`workers` with each open PR's `ci` made the word for its CURRENT head (lead/merge.py § CHECKS THAT NEVER
    STARTED): a reading of an older head, or a claim the PR does not carry yet, reads `pending`; a `none` reads
    `CI_NOT_STARTED` unless `repo_checks(pr_url)` says the repository's PRs never get checks (False). Pure
    apart from `repo_checks`, asked only for a `none`."""
    out = {branch: dict(worker) for branch, worker in workers.items()}
    for worker in out.values():
        ci, url = worker.get("ci"), worker.get("pr_url")
        if ci is None or not isinstance(url, str) or worker.get("pr_state") not in (None, "open"):
            continue
        pr_head, ci_head = str(worker.get("pr_head") or ""), str(worker.get("ci_head") or "")
        claim = str(worker.get("head") or "") if worker.get("stage") == "ready" else ""
        if _SHA.fullmatch(pr_head) and any(_SHA.fullmatch(h) and h != pr_head for h in (ci_head, claim)):
            worker["ci"] = "pending"
        elif ci == "none" and repo_checks(url) is not False:
            worker["ci"] = CI_NOT_STARTED
    return out


def not_started_hold(step_id: str, worker: Mapping[str, Any]) -> dict:
    """NEXT's line for a PR whose checks never started: no verb of the lead's, and never `merge` or `close`."""
    number = pr_number(worker.get("pr_url")) or "?"
    line = f"{step_id}: no checks have started on PR {number} (GitHub Actions down?)"
    return {"verb": "hold", "step": step_id, "pr": number, "why": f"CI {CI_NOT_STARTED}", "line": line}


def pr_number(url: object) -> str | None:
    """`…/pull/112` → `112`, as `lead status` names a PR."""
    tail = url.rstrip("/").rsplit("/", 1)[-1] if isinstance(url, str) else ""
    return tail if tail.isdigit() else None


def merge_waits(worker: Mapping[str, Any]) -> bool:
    """Is this step's PR open and green, so that only a merge is left (by the bridge, or by the operator)?"""
    return bool(worker.get("pr_url")) and worker.get("pr_state") in (None, "open") and worker.get("ci") in ("passing", "none")


def next_actions(
    run: Mapping[str, Any],
    steps: Sequence[Mapping[str, Any]],
    *,
    live: Mapping[str, Mapping | None],
    workers: Mapping[str, Mapping],
    parked: set[str],
    questions: Sequence[Mapping],
    merge: str = DEFAULT_MERGE,
    dirty: Mapping[str, str] | None = None,
    operator_holds: Mapping[str, str] | None = None,
) -> list[dict]:
    """What the lead should do now, worked out from stored and live facts alone. Pure.

    `live` maps a step id to its worker's live snapshot row (absent or None: no live worker); `workers`
    maps a branch to its task-group worker. `merge` is the run's merge setting (§ THE MERGE SETTING): under
    AUTO-MERGE a reviewed, green PR is merged before its step closes; under MANUAL-MERGE it closes as before,
    and a `wait` line names each PR that waits on the operator. A spawn past the operator's boundary is never
    suggested: a `hold` line says why (§ THE OPERATOR'S BOUNDARY). A held run answers one `held` line and nothing
    else (§ A HELD RUN). `dirty` maps a step to what its worktree holds, and such a step is never `close`
    (close.py § A DIRTY TREE, NAMED). Every verb this suggests is re-checked by its route."""
    hold = run.get("hold")
    if hold:
        # Ahead of everything, `end` included (§ A HELD RUN).
        in_flight = [s["step_id"] for s in steps if s["state"] == "spawning" or live.get(s["step_id"]) is not None]
        return [held_action(hold, in_flight=in_flight, questions=len(questions))]
    by_id = {s["step_id"]: s for s in steps}
    past = {s["step_id"]: why for s in steps if (why := scope_refusal(run, s)) is not None}
    merged = {s["step_id"] for s in steps if (workers.get(s.get("branch") or "") or {}).get("pr_state") == "merged"}
    actions: list[dict] = []
    for q in questions:
        actions.append(
            {
                "verb": "answer",
                "step": q["step_id"],
                "question": q["id"],
                "why": "answer it from the plan or an earlier decision, or escalate it",
            }
        )
    worker_live = sum(1 for s in steps if live.get(s["step_id"]) is not None or s["state"] == "spawning")
    room = max(0, run["parallel_max"] - worker_live)
    spare = max(0, run["spawn_cap"] - run["spawns"])
    for s in steps:
        sid, state = s["step_id"], s["state"]
        worker = workers.get(s.get("branch") or "") or {}
        row = live.get(sid)
        # No worker of its own is running and its next move would be a spawn, which is refused: hold it instead.
        if (
            sid in past
            and row is None
            and (state in ("pending", "failed", "reopened") or (state == "working" and s.get("worker_lineage")))
        ):
            if sid not in parked:
                actions.append(scope_hold(sid, past[sid]))
            continue
        if state in ("pending", "failed"):
            if sid in parked:
                continue
            if not deps_met(s, by_id, merged):
                continue
            if operator_holds and sid in operator_holds:
                actions.append({"verb": "hold", "step": sid, "why": "operator gate", "line": operator_holds[sid]})
            elif room > 0 and spare > 0:
                actions.append({"verb": "spawn", "step": sid, "why": "dependencies met" if s["after"] else "ready to start"})
                room -= 1
                spare -= 1
        elif state == "reopened":
            verb = "tell" if row is not None else "spawn --follow-up"
            actions.append({"verb": verb, "step": sid, "why": "an answer overturned the assumption it was built on"})
        elif state == "published":
            ci = worker.get("ci")
            free = row is None or row.get("state") == "free"
            if worker.get("pr_state") == "merged":
                if free:
                    actions.append({"verb": "close", "step": sid, "why": "its PR merged"})
            elif ci == "failing":
                verb = "tell" if row is not None else "spawn --follow-up"
                held = verb != "tell" and sid in past
                actions.append(
                    scope_hold(sid, past[sid]) if held else {"verb": verb, "step": sid, "why": "CI is failing on its PR"}
                )
            elif ci == CI_NOT_STARTED:
                actions.append(not_started_hold(sid, worker))
            elif ci in ("passing", "none") and free:
                verb = "merge" if merge == AUTO_MERGE and merge_waits(worker) else "close"
                actions.append({"verb": verb, "step": sid, "why": f"PR open, CI {ci}"})
        elif state == "reported" and (row is None or row.get("state") == "free"):
            actions.append({"verb": "close", "step": sid, "why": "report saved"})
        elif (
            state == "working"
            and worker.get("pr_state") == "merged"
            and worker.get("stage") != "ready"
            and (row is None or row.get("state") == "free")
        ):
            actions.append({"verb": "close", "step": sid, "why": "its PR merged with no ready report (published by hand)"})
        elif state == "working" and row is None and s.get("worker_lineage"):
            actions.append({"verb": "spawn --follow-up", "step": sid, "why": "its worker session is gone"})
        elif state == "working" and row is not None and (s.get("observed") or {}).get("never_started"):
            # Never `tell`: a tell queues behind the unsent brief. The way out: service.py § A WORKER THAT NEVER
            # RAN A TURN.
            observed = s.get("observed") or {}
            if observed.get("brief_hold") == CODEX_UPDATE_MENU:
                actions.append({"verb": "hold", "step": sid, "why": CODEX_UPDATE_MENU, "line": f"{sid} {CODEX_UPDATE_MENU}"})
            elif brief_typed(observed.get("brief_hold")):
                why = "its brief is typed into its input box and not submitted"
                actions.append({"verb": "nudge", "step": sid, "why": why})
            elif not observed.get("started"):
                why = "its worker is idle and never started (QUEUED says what holds a waiting brief); or `lead abandon` it"
                actions.append({"verb": "spawn --respawn", "step": sid, "why": why})
    for s in steps:
        worker = workers.get(s.get("branch") or "") or {}
        if s["kind"] == "change" and s["state"] == "closed" and worker.get("ci") == CI_NOT_STARTED:
            actions.append(not_started_hold(s["step_id"], worker))  # closed before it merged (`ci_overlay`: open)
        if s["kind"] != "change" or s["state"] not in ("published", "closed") or not merge_waits(worker):
            continue
        if merge == AUTO_MERGE:
            if s["state"] == "closed":  # closed before it merged: the merge is still the lead's to make
                actions.append({"verb": "merge", "step": s["step_id"], "why": f"PR open, CI {worker.get('ci')}"})
            continue
        number = pr_number(worker.get("pr_url")) or "?"
        after = [o["step_id"] for o in steps if s["step_id"] in o["after"] and o["state"] not in FINAL]
        line = f"{s['step_id']} waits for the operator to merge PR {number}" + (
            f" ({', '.join(after)} follow{'s' if len(after) == 1 else ''} it)" if after else ""
        )
        actions.append({"verb": "wait", "step": s["step_id"], "pr": number, "why": "MANUAL-MERGE", "line": line})
    if dirty:
        actions = [refused_close(a, dirty[a["step"]], live=live, past=past) if _dirty_close(a, dirty) else a for a in actions]
    if steps and all(s["state"] in FINAL for s in steps):
        waits = end_wait_words(run)
        why = "every step is closed or abandoned" + (f"; {waits}" if waits else "")
        actions.append({"verb": "end", "step": None, "why": why})
    return actions


def _dirty_close(action: Mapping[str, Any], dirty: Mapping[str, str]) -> bool:
    return action["verb"] == "close" and action.get("step") in dirty


def refused_close(action: Mapping[str, Any], held: str, *, live: Mapping[str, Mapping | None], past: Mapping[str, str]) -> dict:
    """NEXT's line for a step whose close would be refused `dirty`: its worker is told what it left, or, gone,
    followed up (a follow-up past the boundary is held instead). Owned by close.py § A DIRTY TREE, NAMED."""
    sid = action["step"]
    if live.get(sid) is None and sid in past:
        return scope_hold(sid, past[sid])
    verb = "tell" if live.get(sid) is not None else "spawn --follow-up"
    return {"verb": verb, "step": sid, "why": f"close would be refused: {held}"}
