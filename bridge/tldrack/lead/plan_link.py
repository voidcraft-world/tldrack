"""A LEAD run and the plan it follows: which step is which, and how the plan hears what the run did.

A run is tied to its plan by `plan_path`, which every run already stores: the plan at that path, or
the plan imported from it (`plans.py` `plan_for_path`). A run step is tied to a plan step by
`plan_step_of`, the ONE join, used by `/lead/state` (so the page never guesses) and by `reconcile`:

1. the `plan_step` stored when the step was added (`lead step add --plan-step 24.2`);
2. else the step's title, when it opens with exactly one of the plan's step ids (`24.2 A load timeline`,
   `03.1 · A budget per stage`). That is how leads titled steps before the link existed, so a run already
   in flight joins its plan without being restarted.

THE PLAN HEARS IT FROM THE RUN, NOT FROM THE WORKER. `reconcile` reads the run's steps as the bridge
holds them and moves the plan to match:

- a step with a worker on it (spawning to published) claims its plan step for that worker;
- a closed report proves its work. A closed change needs its own verified merge (`merge_proof`
  from `/lead/state`, owned by `lead/close.py`). A change closed on an open PR waits for that proof.
- an abandoned step gives back the claim its worker held.

THE OPERATOR'S VERDICT. Proof ticks an ungated step. On an operator gate it releases the worker's
claim and goes in the plan's notes. The note survives `plan reopen` and tells the next pass that the
proof was already announced. The step stays open and its dependents wait. Only on the operator's
own words does the lead run `tldrack plan done <id> "<verdict>"`. Until the run step closes with
proof, `led_step` refuses that hand tick. NEXT reads the same gate from the mirror, so the lead
can still spawn a worker for evidence without being prompted to do so.

It is one idempotent pass and not a hook on each verb: the lead's CLI runs it after `status`,
`spawn`, `close` and `abandon`, and a pass that found nothing to do writes nothing. A crash between
the bridge's close and the tick therefore heals on the next `lead status`. The CLI runs it, not the
bridge: the bridge never opens the plan file (`plans.py` owns why).

An ungated step that still follows something unfinished waits for the plan's order
(`plan_doc.mark_done`). Its tick lands once what it follows does.

A NOTE ADDED AFTER THE STEP WAS REGISTERED. `lead step add --plan-step` stores the brief the plan
gave at that moment, and the bridge serves that stored text. A note written later (`tldrack plan
note`, often hours later in an unattended run, from main or from a worker's worktree) would never
reach the worker who runs the step. So `lead brief` also serves `notes_to_add`: each line of the plan
step's notes, as the bridge's mirror holds them, that the stored brief does not already carry, below
it. Line against line, never a substring: a stored brief rendered from the plan carries its notes as
`Notes: <first>` and one line each after (`plan_doc.brief_text`), and a note is always one line
(`plan_doc.add_note`), so every note shows exactly once whether it came before the registration or
after it, and a brief the lead wrote by hand gets the plan's notes too. The mirror is current because
the note pushes it, and `lead spawn` pushes it again before the worker starts (`lead/cli.py`).

A STEP STARTS ON WHAT THE PLAN SAYS NOW. A tell is typed once the worker's turn is over (pane_typist.py §
WHEN IT IS SAFE), so a correction sent after the spawn meets finished work. What a worker must know before it
starts is in its brief or it comes too late. So a first spawn, right after its CLI pushed the plan
(`plan_current`), does two things (`lead/service.py` `_spawn`):

- It gives the step the brief the plan gives now (`led_brief`), in place of the one stored at the
  registration, so a `change` corrected since then reaches the worker. Only a brief the plan gave is replaced
  (`plan_doc.is_led_brief`): one the lead wrote is the lead's.
- It refuses while the brief says the step follows something unfinished and no note says why it may start
  (`unexplained`). A waived gate is the usual one: the brief reads `WAITS ON 1.2`, and only the lead knows it
  was waived. The note opens with that step's id. What the run's own order holds is not asked about: the
  bridge spawns nothing before that has landed. An operator gate is, since its work can land with no verdict.

A failed push leaves the stored brief intact. Even an older mirror can still hold a first spawn on an
unfinished dependency with required checks. A note cannot waive that hold. Reconcile and push a fresh
plan to clear it. For information outside the plan, `before_it_starts` tells a lead who sends it to a
starting worker where it belongs.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from tldrack import plan_checks, plan_doc
from tldrack.lead.close import merge_proof
from tldrack.lead.runs import MAX_BRIEF, kind_token
from tldrack.plan_doc import PlanError

#: A worker is on the step, or its work is waiting on the lead.
ACTIVE = ("spawning", "working", "ready", "published", "reopened")
_LEADING_ID = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]{0,15})(?=$|[\s·:—–])")


def plan_step_of(run_step: Mapping, plan: Mapping) -> str | None:
    """The plan step this run step delivers, or None (module note: the one join)."""
    ids = {step["id"] for step in plan.get("steps") or []}
    stored = run_step.get("plan_step")
    if isinstance(stored, str) and stored in ids:
        return stored
    return next((token for token in leading_tokens(run_step.get("title")) if token in ids), None)


def leading_tokens(title: object) -> tuple[str, ...]:
    """The id a title opens with, as written and with trailing punctuation dropped (`24.2.` → `24.2`), or ()."""
    lead = _LEADING_ID.match(str(title or ""))
    return (lead.group(1), lead.group(1).rstrip("._-")) if lead is not None else ()


def notes_to_add(run_step: Mapping, stored_brief: str, plan: Mapping | None) -> list[str]:
    """The plan step's notes the stored brief does not carry, in the plan's order (module note: a note added
    after the step was registered). Empty for a step no plan step joins, or with no plan."""
    if plan is None:
        return []
    plan_step_id = plan_step_of(run_step, plan)
    if plan_step_id is None:
        return []
    carried = set()
    for line in stored_brief.splitlines():
        line = line.strip()
        carried.add(line)
        if line.startswith(plan_doc.NOTES_LEAD):
            carried.add(line[len(plan_doc.NOTES_LEAD) :].strip())
    notes = plan_doc.note_lines(plan_doc.step_of(plan, plan_step_id).get("notes"))
    return [note for note in dict.fromkeys(notes) if note not in carried]


def led_brief(plan: Mapping, plan_step_id: str, plan_path: str) -> str:
    """The brief a run step gets from its plan step. One too long for the store says where the rules are instead."""
    text = plan_doc.brief_text(plan, plan_step_id, plan_path, led=True)
    return text if len(text) <= MAX_BRIEF else plan_doc.brief_text(plan, plan_step_id, plan_path, led=True, rules=False)


def current_brief(run_step: Mapping, plan: Mapping, plan_path: str) -> str | None:
    """The step's brief as the plan gives it now, or None to keep the stored one (module note: a step starts on what
    the plan says now)."""
    plan_step_id = plan_step_of(run_step, plan)
    if plan_step_id is None or not plan_doc.is_led_brief(run_step["brief"], plan_step_id):
        return None
    text = led_brief(plan, plan_step_id, plan_path)
    return text if text != run_step["brief"] and len(text) <= MAX_BRIEF else None


def unexplained(run_step: Mapping, run_steps: Sequence[Mapping], plan: Mapping) -> list[str]:
    """The unfinished plan steps this one follows with no note that opens with their id (module note: a step starts
    on what the plan says now). Empty for a brief the lead wrote: it does not say that the step waits."""
    plan_step_id = plan_step_of(run_step, plan)
    if plan_step_id is None or not plan_doc.is_led_brief(run_step["brief"], plan_step_id):
        return []
    step = plan_doc.step_of(plan, plan_step_id)
    if step["state"] in plan_doc.SETTLED:  # it takes no note, so none is asked for
        return []
    gates = {row["id"] for row in plan["steps"] if row.get("gate") == "operator"}
    ordered = {plan_step_of(row, plan) for row in run_steps if row["step_id"] in run_step["after"]} - gates
    explained = {token for line in plan_doc.note_lines(step.get("notes")) for token in leading_tokens(line)}
    return [dep for dep in plan_doc.waits_on(plan, step) if dep not in ordered and dep not in explained]


def unexplained_refusal(run_step: Mapping, plan: Mapping, deps: Sequence[str]) -> str:
    """Why a spawn waits for a note on each of `deps`, with the command that writes it."""
    target = plan_step_of(run_step, plan)
    notes = "; ".join(f'`tldrack plan note {target} "{dep}: <why {target} may start now>"`' for dep in deps)
    return (
        f"plan step {target} follows {', '.join(deps)}, not done in the plan, and its brief does not say why it may start. "
        f"A tell after the spawn comes too late. If it may start, say so first: {notes}. Then spawn it again"
    )


def before_it_starts(run_step: Mapping, plan: Mapping | None, tell: str) -> str:
    """What a lead hears when it tells a worker that is still starting (module note: a step starts on what the plan
    says now)."""
    late = f"{run_step['step_id']} reads this only when its first turn ends."
    target = plan_step_of(run_step, plan) if plan is not None else None
    if target is None:
        return late
    return (
        f'{late} Must it know this before it starts? `tldrack plan note {target} "…"` now: its brief carries every note '
        f"written before it runs `tldrack lead brief`. Then `tldrack lead drop {tell}`."
    )


def annotate(state: dict, plan_for_path: Callable[[object], dict | None]) -> dict:
    """`/lead/state` with each run's `plan_key` and each step's `plan_step` filled in (additive keys)."""
    for run in state.get("runs") or []:
        found = plan_for_path(run.get("plan_path"))
        run["plan_key"] = found["key"] if found else None
        for step in run.get("steps") or []:
            step["plan_step"] = plan_step_of(step, found["plan"]) if found else None
    for run in state.get("ended_runs") or []:
        found = plan_for_path(run.get("plan_path"))
        run["plan_key"] = found["key"] if found else None
    return state


def picked_plan(payload: dict, get_plan: Callable[[object], dict | None] | None) -> bool:
    """LEAD THIS PLAN: a launch that names a mirrored plan by `plan`, its key. Rewrites `payload` in place
    so the launch carries that plan's `plan_path`, and answers False when the key names no plan.

    The page never names a path. A path the request carried is dropped first, so the only path that can
    reach a lead's first prompt is one this bridge's own mirror holds."""
    payload.pop("plan_path", None)
    key = payload.pop("plan", None)
    if key is None:
        return True
    found = get_plan(key) if get_plan is not None else None
    if found is None:
        return False
    payload["plan_path"] = found["path"]
    return True


def proof_of(run_step: Mapping) -> str | None:
    """Proof of a closed run step's work, or None (module note). A report step: its
    saved report, named by the PR, branch or step. A change step: its verified merge alone. Reads a step as
    `/lead/state` serves it (`merge_proof`) or as the store holds it."""
    if kind_token(run_step.get("kind")) == "report":
        return str(run_step.get("pr_url") or run_step.get("branch") or f"run step {run_step.get('step_id')}")
    proof = run_step["merge_proof"] if "merge_proof" in run_step else merge_proof(run_step)
    if not isinstance(proof, Mapping):
        return None
    return str(proof.get("url") or run_step.get("pr_url") or run_step.get("branch") or f"run step {run_step.get('step_id')}")


def led_step(run_steps: Sequence[Mapping], plan: Mapping, plan_step_id: str) -> Mapping | None:
    """The run step that still owes work or proof for `plan_step_id`, blocking even a verdict by hand."""
    return next(
        (
            step
            for step in run_steps
            if plan_step_of(step, plan) == plan_step_id
            and (step.get("state") not in ("closed", "abandoned") or (step.get("state") == "closed" and proof_of(step) is None))
        ),
        None,
    )


def delivered_heads(run_steps: Sequence[Mapping], plan: Mapping, step_id: str) -> list[str | None]:
    """The exact head for a checked change. A saved report or multiple deliveries cannot choose a revision."""
    heads = []
    for step in run_steps:
        if step.get("state") != "closed" or plan_step_of(step, plan) != step_id:
            continue
        proof = step["merge_proof"] if "merge_proof" in step else merge_proof(step)
        heads.append(proof.get("head") if kind_token(step.get("kind")) == "change" and isinstance(proof, Mapping) else None)
    return heads


def check_hold(run_step: Mapping, plan: Mapping) -> str | None:
    """A run dependency can settle before its checked plan step passes. Keep NEXT and spawn in agreement."""
    pending = {s["id"] for s in plan["steps"] if s.get("checks") and s["state"] not in plan_doc.SETTLED}
    if pending and (linked := plan_step_of(run_step, plan)):
        waiting = [dep for dep in plan_doc.step_of(plan, linked)["after"] if dep in pending]
        if waiting:
            return f"{run_step['step_id']} waits for verified completion of {', '.join(waiting)}"
    return None


def operator_holds(run_steps: Sequence[Mapping], plan: Mapping | None) -> dict[str, str]:
    """NEXT lines for steps with an open operator gate or waiting directly on one. Advisory only."""
    if not plan:
        return {}
    gates = {s["id"] for s in plan["steps"] if s.get("gate") == "operator" and s["state"] not in plan_doc.SETTLED}
    if not gates and not any(s.get("checks") for s in plan["steps"]):
        return {}
    holds = {}
    for step in run_steps:
        linked = plan_step_of(step, plan)
        if linked is None:
            continue
        sid = step["step_id"]
        if check := check_hold(step, plan):
            holds[sid] = check
        elif linked in gates:
            holds[sid] = f"{sid} is with the operator"
        elif waiting := [dep for dep in plan_doc.step_of(plan, linked)["after"] if dep in gates]:
            holds[sid] = f"{sid} waits for the operator's verdict on {', '.join(waiting)}"
    return holds


def reconcile(plan: dict, run_steps: list[Mapping], *, now: str, today: str, directory: Path | None = None) -> list[str]:
    """Move `plan` to match the run (module note). Returns one line per change or per tick it had to leave."""
    said: list[str] = []
    for run_step in run_steps:
        plan_step_id = plan_step_of(run_step, plan)
        if plan_step_id is None:
            continue
        step = plan_doc.step_of(plan, plan_step_id)
        state, worker = run_step.get("state"), run_step.get("worker_session")
        holder = (step.get("claim") or {}).get("by")
        try:
            if state == "closed" and step["state"] == "dropped":
                said.append(
                    f"plan: {plan_step_id} not ticked (the plan dropped it: `tldrack plan reopen {plan_step_id}` to record the work)"
                )
            elif state == "closed" and step["state"] != "done":
                proof = proof_of(run_step)
                if proof is None:
                    said.append(
                        f"plan: {plan_step_id} not ticked ({run_step.get('step_id')} is closed; its PR is not verified merged yet)"
                    )
                elif step.get("gate") == "operator":
                    if not plan_doc.add_note(plan, plan_step_id, f"Work complete · {proof}"):
                        continue
                    if step["state"] == "doing":
                        plan_doc.reopen(plan, plan_step_id)
                    said.append(f"plan: {plan_step_id} work is in · {proof} · awaiting the operator's verdict")
                else:
                    plan_doc.mark_done(
                        plan,
                        plan_step_id,
                        proof,
                        today,
                        verify=lambda checked_step: _verify(directory, checked_step, run_steps, plan),
                    )
                    said.append(f"plan: {plan_step_id} done · {proof}")
            elif state in ACTIVE and step["state"] in ("todo", "doing"):
                by = str(worker or f"run step {run_step.get('step_id')}")
                if plan_doc.claim(plan, plan_step_id, by, now, force=True):
                    said.append(f"plan: {plan_step_id} doing · {by}")
            elif state == "abandoned" and step["state"] == "doing" and holder and holder == worker:
                plan_doc.reopen(plan, plan_step_id)
                said.append(f"plan: {plan_step_id} back to todo ({run_step.get('step_id')} was abandoned)")
        except PlanError as err:
            said.append(f"plan: {plan_step_id} not ticked ({err})")
    return said


def _verify(directory: Path | None, step: dict, run_steps: Sequence[Mapping], plan: Mapping) -> dict:
    heads = delivered_heads(run_steps, plan, step["id"])
    if directory is None or len(heads) != 1 or not heads[0] or led_step(run_steps, plan, step["id"]) is not None:
        raise PlanError("checks need one verified merged change")
    return plan_checks.require(directory, step, heads[0])
