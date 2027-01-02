"""The subset of NEXT that a lead may hand to the bridge in a bounded batch.

A preview neither consumes events nor assumes the actions will succeed. A step from this list is
still subject to every check of spawn or close. At each action the CLI sends back the run and one
exact choice. The bridge computes the list again. Never extract a command from a worker's text.

Close first: a merged PR can already make NEXT offer its dependents. Wait for the verified close
and the plan reconciliation before spending a worker slot on them. Even under MANUAL-MERGE the
automatic close requires proof that the claimed revision landed. Saved reports, review results,
follow-ups and exceptions are for the lead. All work is already registered: no plan expansion.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from tldrack import plan_doc
from tldrack.lead import plan_link
from tldrack.lead.close import merge_proof
from tldrack.lead.reviews import LeadReviews
from tldrack.lead.tells import TELL_KIND


def preview(run: Mapping, view: Mapping, news: Sequence[Mapping]) -> dict:
    """Ready actions in order, or the first reason to return control. Only 'working' can continue a wait."""
    rows = {s["step_id"]: s for s in view["steps"]}
    plan = view["plan"]
    follows_plan = bool(run["plan_waves"] or plan or any(s.get("plan_step") for s in rows.values()))
    result = {"ok": True, "run": run["id"], "plan": follows_plan}

    def stop(code: str, reason: str) -> dict:
        return {**result, "actions": [], "stop_code": code, "reason": reason}

    if run["hold"] or not run["scope"]:
        return stop("held_or_unscoped", "held or missing scope")
    if follows_plan and plan is None:
        return stop("missing_plan", "missing plan mirror")
    if view["decisions"] or view["questions"]:
        return stop("decision_or_question", "open decision or question")
    if any(e["kind"] != "merged" for e in news):
        return stop("other_news", "unread worker or operator news")
    if any(q["kind"] == TELL_KIND for q in view["queued"]):
        return stop("queued_tell", "queued tell")

    starts, closes = [], []
    for action in view["next"]:
        sid, verb = action["step"], action["verb"]
        if verb not in ("spawn", "close"):
            return stop("manual_next", f"NEXT needs the lead ({verb})")
        step = rows[sid]
        if step.get("outside_plan") or sid in view["outside"]:
            return stop("outside_plan", f"{sid} is outside the plan")
        if plan:
            linked = plan_link.plan_step_of(step, plan)
            if not linked or linked != step["plan_step"]:
                return stop("missing_link", f"{sid} needs an explicit plan step")
            target = plan_doc.step_of(plan, linked)
            if target.get("gate") == "operator" or target["state"] in ("dropped", "done"):
                return stop("plan_gate", f"{sid} needs a lead to check the plan")
        if verb == "close":
            worker = view["workers"].get(step["branch"], {})
            if (
                step["state"] != "published"
                or step["kind"] != "change"
                or worker.get("pr_state") != "merged"
                or LeadReviews.chosen(run, step)
            ):
                return stop("review", f"{sid} needs review before close")
            closes.append({"verb": "close", "step": sid})
        else:
            if step["state"] != "pending" or step["attempts"]:
                return stop("retry", f"{sid} needs a lead to start")
            starts.append({"verb": "spawn", "step": sid})

    if closes:
        return {**result, "actions": closes}
    for event in news:
        merged = rows.get(event["step_id"])
        if not merged or merged["state"] != "closed" or not merge_proof(merged):
            return stop("unverified_merge", "merge needs verification")
    if plan and news:
        # The worker may already be closed: its PR has just earned the proof for its plan tick.
        result["reconcile"] = True
    for start in starts:
        sid = start["step"]
        step = rows[sid]
        for dep in step["after"]:
            before = rows[dep]
            if before["state"] != "closed" or not plan_link.proof_of(before):
                return stop("dependency", f"{sid} needs proof of {dep}")
        if plan:
            if plan_doc.step_status(plan, plan_doc.step_of(plan, step["plan_step"])) != "ready":
                return stop("plan_wait", f"{sid} is not ready in the plan")
    if starts:
        return {**result, "actions": starts}
    if view["worker_live"]:
        return stop("working", "working")
    return stop("no_action", "no routine action")
