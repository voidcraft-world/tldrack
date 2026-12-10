"""What a LEAD run of 2026-11-27 could not do, one test per fault: close a step published by hand
(lead/close.py § DELIVERED BY HAND), withdraw a moot escalation (inbox.py § WITHDRAWN), see and drop a
held tell (pane_typist.py § QUEUED), hear of a worker that never started (lead/watcher.py), and read a
long question whole."""

from dataclasses import replace

import pytest
from lead_fakes import CLAUDE_BOX, H1, H2, build, launch_and_start, ok, worker_appears

from tldrack.lead.close import BY_HAND, CloseFacts, decide_close, delivery
from tldrack.lead.runs import QUESTION_SHOWN, next_actions
from tldrack.lead.watcher import NEVER_STARTED_SECONDS, observe, worker_facts
from tldrack.pane_typist import STALE_SECONDS

LEAD_ID = "11111111-1111-4111-8111-111111111111"
WORKER_ID = "22222222-2222-4222-8222-222222222222"
DRAFT = CLAUDE_BOX.replace("\n❯", "\n❯ the operator is typing", 1)

BY_HAND_FACTS = CloseFacts(
    run_open=True,
    step_known=True,
    kind="change",
    worker_session="wt-x",
    recorded_lineage=WORKER_ID,
    run_identity=LEAD_ID,
    live_lineage=WORKER_ID,
    live_parent=LEAD_ID,
    live=True,
    state="free",
    tree_clean=True,
    merged_head=H1,
    head_at_merge=True,
)


# ── fault 2: a step published by hand ─────────────────────────────────────────


def test_a_merged_pr_at_the_trees_clean_head_closes_without_a_claim():
    assert decide_close(BY_HAND_FACTS) == (None, "closed") and delivery(BY_HAND_FACTS) == BY_HAND
    assert decide_close(replace(BY_HAND_FACTS, merged_head=None))[0] == "no_claim"
    assert decide_close(replace(BY_HAND_FACTS, head_at_merge=False))[0] == "unmerged_commits"
    assert decide_close(replace(BY_HAND_FACTS, head_at_merge=None))[0] == "git_error"
    assert decide_close(replace(BY_HAND_FACTS, tree_clean=False))[0] == "dirty"
    assert decide_close(replace(BY_HAND_FACTS, state="busy"))[0] == "busy"
    assert decide_close(replace(BY_HAND_FACTS, open_questions=["D-1"]))[0] == "open_question"
    claimed = replace(BY_HAND_FACTS, claim_head=H1, claim_published=True, head_published=True)
    assert delivery(claimed) == "ready", "a claim is the normal door, whatever merged"


@pytest.fixture
def by_hand(tmp_path):
    """One working step whose `ready` never got through: the operator pushed the branch, and its PR merged."""
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1", "S2"))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    branch = service.runs.step(run_id, "S1")["branch"]
    fake.worktree.worker(branch).update(pr_url="https://github.com/o/r/pull/412", pr_state="merged", pr_head=H1)
    fake.gh.open_pr(branch, H1, number=412)["state"] = "MERGED"
    service.tick()
    return service, fake, lead, run_id, worker


def test_close_takes_a_step_published_by_hand_and_records_how(by_hand):
    service, fake, lead, run_id, worker = by_hand
    assert service.runs.step(run_id, "S1")["state"] == "working", "no ready report ever arrived"
    status = ok(service.handle("status", {}, lead))
    assert {"verb": "close", "step": "S1", "why": "its PR merged with no ready report (published by hand)"} in status["next"]
    fake.git.head = H2  # the tree moved on after the merge: those commits are on no base
    refused = service.handle("close", {"step": "S1"}, lead)
    assert refused[0] == 409 and refused[1]["code"] == "unmerged_commits" and fake.killed == []
    fake.git.head = H1
    body = ok(service.handle("close", {"step": "S1"}, lead))
    assert body == {"ok": True, "step": "S1", "killed": True, "delivered": BY_HAND, "merged": True} and fake.killed == [worker]
    step = service.runs.step(run_id, "S1")
    assert step["state"] == "closed"
    assert step["close_facts"]["delivered"] == BY_HAND and step["close_facts"]["merged_head"] == H1
    assert "delivered by hand (no ready report)" in ok(service.handle("status", {}, lead))["text"]
    assert service.handle("close", {"step": "S1"}, lead)[0] == 409, "closed once"


def test_an_unmerged_step_with_no_claim_still_refuses(by_hand):
    service, fake, lead, run_id, _ = by_hand
    fake.worktree.worker(service.runs.step(run_id, "S1")["branch"]).update(pr_state="open")
    assert service.handle("close", {"step": "S1"}, lead)[1]["code"] == "no_claim"


def test_a_step_abandoned_with_its_work_merged_can_be_closed_after_all(by_hand):
    service, fake, lead, run_id, worker = by_hand
    fake.drop(worker)  # the operator killed the session by hand: the only way out before
    ok(service.handle("abandon", {"step": "S1", "reason": "close refused"}, lead))
    ok(service.handle("abandon", {"step": "S2", "reason": "not needed"}, lead))
    body = ok(service.handle("close", {"step": "S1"}, lead))
    assert body["delivered"] == BY_HAND and body["killed"] is False
    assert service.runs.step(run_id, "S1")["state"] == "closed"
    refused = service.handle("close", {"step": "S2"}, lead)
    assert refused[0] == 409 and "abandoned" in refused[1]["error"], "nothing merged: it stays abandoned"


def test_next_actions_offers_the_by_hand_close_only_for_a_free_or_gone_worker():
    run = {"parallel_max": 3, "spawn_cap": 9, "spawns": 1}
    steps = [{"step_id": "S1", "state": "working", "branch": "b", "after": [], "kind": "change", "worker_lineage": WORKER_ID}]
    workers = {"b": {"pr_state": "merged", "stage": "queued"}}

    def verbs(row):
        return [a["verb"] for a in next_actions(run, steps, live={"S1": row}, workers=workers, parked=set(), questions=[])]

    assert verbs({"state": "free"}) == ["close"] and verbs(None) == ["close"]
    assert verbs({"state": "busy"}) == []


# ── fault 3: a moot escalation ────────────────────────────────────────────────


def test_a_lead_withdraws_its_own_moot_escalation_and_the_step_unparks(by_hand):
    service, fake, lead, run_id, _ = by_hand
    key = ok(service.handle("escalate", {"title": "The bridge will not publish S1", "blocking": True, "steps": ["S1"]}, lead))[
        "key"
    ]
    assert service.handle("close", {"step": "S1"}, lead)[1] == {
        "ok": False,
        "code": "open_question",
        "error": f"open questions: {key}",
    }
    assert service.handle("escalate", {"withdraw": key}, lead)[0] == 400, "a withdrawal says why"
    body = ok(service.handle("escalate", {"withdraw": key, "reason": "PR 412 merged: nothing left to decide"}, lead))
    assert body == {"ok": True, "key": key, "outcome": "withdrawn", "unparked": ["S1"]}
    assert service.inbox.open_rows(run_id) == [] and service.inbox.parked_steps(run_id) == set()
    (row,) = service.inbox.withdrawn_rows(run_id)
    assert row["reason"] == "PR 412 merged: nothing left to decide" and row["by"] == f"lead {lead}" and row["steps"] == ["S1"]
    assert (
        f"{key} The bridge will not publish S1 · withdrawn by the lead: PR 412 merged"
        in ok(service.handle("status", {}, lead))["text"]
    )
    assert service.handle("escalate", {"withdraw": key, "reason": "again"}, lead)[0] == 409
    assert ok(service.handle("close", {"step": "S1"}, lead))["delivered"] == BY_HAND


def test_only_a_decision_this_runs_lead_opened_can_be_withdrawn(by_hand):
    service, fake, lead, run_id, worker = by_hand
    routing = service.inbox.ask(source="routing", run_id=run_id, steps=["S1"], blocking=True, title="t", detail="d")["key"]
    other = service.inbox.ask(source="lead", run_id="R0000-0000", steps=[], blocking=True, title="t2", detail="d")["key"]
    for key in (routing, other, "D-nope"):
        assert service.handle("escalate", {"withdraw": key, "reason": "moot"}, lead)[0] == 404
    assert service.handle("escalate", {"withdraw": routing, "reason": "moot"}, worker)[0] in (403, 409), "never a worker"
    assert len(service.inbox.open_rows()) == 2


# ── fault 4, second half: a held tell ─────────────────────────────────────────


def test_a_held_tell_is_listed_can_be_dropped_and_goes_stale_with_a_wake(by_hand):
    service, fake, lead, run_id, worker = by_hand
    fake.panes[worker] = DRAFT
    first = ok(service.handle("tell", {"step": "S1", "text": "use 410"}, lead))
    assert first["delivered"] is False and first["hold"] == "a draft is in the input box" and first["ahead"] == 0
    second = ok(service.handle("tell", {"step": "S1", "text": "no: use 404"}, lead))
    assert second["ahead"] == 1 and not any("use 4" in text for _, text in fake.typed)
    queued = ok(service.handle("status", {}, lead))["queued"]
    assert [(item["id"], item["step_id"], item["kind"]) for item in queued] == [
        (first["id"], "S1", "tell"),
        (second["id"], "S1", "tell"),
    ]
    assert "QUEUED" not in ok(service.handle("status", {}, lead))["text"], "seconds old: the tell's own answer said it"
    # The lead takes the first one back; only a worker of ITS run, only a line still waiting.
    assert ok(service.handle("drop", {"queued": first["id"]}, lead))["dropped"] == first["id"]
    assert service.handle("drop", {"queued": first["id"]}, lead)[0] == 409
    assert service.handle("drop", {"queued": "nope"}, lead)[0] == 400
    assert [item["id"] for item in ok(service.handle("status", {}, lead))["queued"]] == [second["id"]]


def test_a_background_workers_tell_arrives_when_its_prompt_clears(by_hand):
    service, fake, lead, _, worker = by_hand
    next(row for row in fake.rows if row["session"] == worker)["state"] = "background"
    fake.panes[worker] = DRAFT
    told = ok(service.handle("tell", {"step": "S1", "text": "review the result"}, lead))
    assert not told["delivered"]
    fake.panes[worker] = CLAUDE_BOX + "1 background task"
    service.tick()
    service.tick()
    assert len([text for name, text in fake.typed if name == worker and "review the result" in text]) == 1
    assert service.typist.pending(worker) == []


def test_a_tell_held_past_its_age_is_never_typed_late_and_its_lead_is_woken(by_hand):
    service, fake, lead, run_id, worker = by_hand
    clock = service._clock
    fake.panes[worker] = DRAFT
    told = ok(service.handle("tell", {"step": "S1", "text": "use 410"}, lead))
    clock.now += 90
    service.tick()
    text = ok(service.handle("status", {}, lead))["text"]
    assert f"  {told['id']} S1 tell waiting 1m: a draft is in the input box" in text
    clock.now += STALE_SECONDS["tell"]
    service.tick()
    fake.panes[worker] = CLAUDE_BOX  # the draft is gone at last: nothing arrives an hour late
    service.tick()
    assert [text for _, text in fake.typed if "use 410" in text] == []
    assert service.typist.pending(worker) == []
    events = [e for e in service.runs.history(run_id, 200) if e["kind"] == "undelivered"]
    assert len(events) == 1 and events[0]["step_id"] == "S1" and events[0]["detail"]["why"] == "a draft is in the input box"
    assert any("S1 never got your tell" in text for session, text in fake.typed if session == lead), "the lead is woken"


def test_a_superseding_tell_drops_the_ones_it_replaces(by_hand):
    service, fake, lead, run_id, worker = by_hand
    fake.panes[worker] = DRAFT
    ok(service.handle("tell", {"step": "S1", "text": "use 410"}, lead))
    body = ok(service.handle("tell", {"step": "S1", "text": "use 404", "supersede": True}, lead))
    assert body["superseded"] == 1 and body["ahead"] == 0
    fake.panes[worker] = CLAUDE_BOX
    service.tick()
    assert [text for session, text in fake.typed if session == worker and "use 4" in text] == [fake.typed[-1][1]]
    assert "use 404" in fake.typed[-1][1]


# ── fault 5: the first prompt ─────────────────────────────────────────────────


def test_a_claude_workers_brief_is_queued_never_handed_to_the_create_job(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    session = ok(service.handle("spawn", {"step": "S1"}, lead))["session"]
    assert "prompt" not in fake.worktree.creates[0], "the plugin types nothing: the typist owns the first line"
    (queued,) = service.typist.pending(session)
    assert queued["kind"] == "brief" and queued["lineage"] is None
    # The pane is a shell asking a question, not Claude's input: the brief waits, and status says why.
    fake.panes[session] = "[oh-my-zsh] Would you like to update? [Y/n] "
    worker_appears(service, fake, lead, "S1", run_id)
    assert [text for name, text in fake.typed if name == session] == []
    clock.now += 90
    service.tick()
    assert "brief waiting 1m: no Claude input box in the pane" in ok(service.handle("status", {}, lead))["text"]
    fake.panes[session] = CLAUDE_BOX
    service.tick()
    (typed,) = [text for name, text in fake.typed if name == session]
    assert typed.startswith("<lead-message") and "lead brief" in typed


def fresh_facts(state="free", fresh=True, prompted=False):
    row = {"live": True, "state": state, "fresh": fresh, "lineage": {"id": WORKER_ID, "parent_id": LEAD_ID}}
    if prompted:
        row["prompted"] = True
    return worker_facts(row, {})


def watch(step, facts, now):
    return observe(step, facts, run_identity=LEAD_ID, now=now, spawned_at=0.0, create_error=None, open_question=False)


def test_a_worker_alive_idle_and_never_started_is_reported_once():
    step = {"state": "working", "observed": {}, "worker_lineage": WORKER_ID}
    updates, events = watch(step, fresh_facts(), 10.0)
    assert events == [] and updates["observed"]["seen_at"] == 10.0 and not updates["observed"]["started"]
    step["observed"] = updates["observed"]
    assert watch(step, fresh_facts(), 10.0 + NEVER_STARTED_SECONDS - 1) == ({}, [])
    updates, events = watch(step, fresh_facts(), 11.0 + NEVER_STARTED_SECONDS)
    assert events == [("never_started", {})]
    step["observed"] = updates["observed"]
    assert watch(step, fresh_facts(), 9999.0) == ({}, []), "once per spawn"
    # A fresh Codex reports no hook before its first turn: `unknown` is not started either.
    codex = {"state": "working", "observed": {}, "worker_lineage": WORKER_ID}
    codex["observed"] = watch(codex, fresh_facts(state="unknown", fresh=False), 10.0)[0]["observed"]
    assert watch(codex, fresh_facts(state="unknown", fresh=False), 500.0)[1] == [("never_started", {})]


@pytest.mark.parametrize("state, prompted", [("busy", False), ("attention", False), ("background", False), ("free", True)])
def test_a_worker_that_ran_a_turn_is_never_called_unstarted(state, prompted):
    step = {"state": "working", "observed": {}, "worker_lineage": WORKER_ID}
    step["observed"] = watch(step, fresh_facts(), 10.0)[0]["observed"]
    updates, events = watch(step, fresh_facts(state=state, fresh=False, prompted=prompted), 20.0)
    assert updates["observed"]["started"] is True
    step["observed"] = updates["observed"]
    # Idle again afterwards, even on a row that reads fresh: it has worked.
    assert [kind for kind, _ in watch(step, fresh_facts(), 9999.0)[1]] in ([], ["stopped"])


def test_the_lead_is_woken_for_a_worker_that_never_started(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    session = ok(service.handle("spawn", {"step": "S1"}, lead))["session"]
    fake.panes[session] = "user@mac ~ % "
    lead_identity = service.runs.run(run_id)["lead_identity"]
    fake.row(session, WORKER_ID, parent=lead_identity)["fresh"] = True
    service.tick()
    clock.now += NEVER_STARTED_SECONDS + 5
    service.tick()
    assert any("S1's worker never started" in text for name, text in fake.typed if name == lead)
    status = ok(service.handle("status", {}, lead))
    assert [a["verb"] for a in status["next"] if a["step"] == "S1"] == ["spawn --respawn"], "a tell would queue behind it"
    assert "brief waiting" in status["text"], "and status names what holds its brief"


# ── small: a long question ────────────────────────────────────────────────────


def test_a_long_question_is_kept_whole_and_status_says_where_the_rest_is(by_hand):
    service, fake, lead, run_id, worker = by_hand
    asked = "Which of these holds? " + "detail " * 300
    qid = ok(service.handle("ask", {"text": asked, "blocking": True}, worker))["question"]
    whole = " ".join(asked.split())
    status = ok(service.handle("status", {}, lead))
    assert status["questions"] == [{"id": qid, "step_id": "S1", "blocking": 1, "assumption": None, "text": whole}]
    assert whole not in status["text"] and whole[:QUESTION_SHOWN] in status["text"]
    assert f"`tldrack lead question {qid}` prints all of it" in status["text"]
    body = ok(service.handle("question", {"question": qid}, lead))
    assert whole in body["text"] and body["question"]["text"] == whole
    assert service.handle("question", {"question": "Q-000000"}, lead)[0] == 404
