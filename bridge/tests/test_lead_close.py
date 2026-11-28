"""The verified close (lead/close.py): the truth table, then the route doing it for real."""

from dataclasses import replace
from pathlib import Path

import pytest
from lead_fakes import H1, H2, FakeGit, build, clean_up, worker_appears, launch_and_start, ok, publish

from tldrack.lead.close import CloseFacts, Tree, decide_close, delivered, delivered_tip, head_is, tree_head

LEAD_ID = "11111111-1111-4111-8111-111111111111"
WORKER_ID = "22222222-2222-4222-8222-222222222222"
PR = "https://github.com/o/r/pull/7"

PASSING = CloseFacts(
    run_open=True,
    step_known=True,
    kind="ship",
    worker_session="wt-x",
    recorded_lineage=WORKER_ID,
    run_identity=LEAD_ID,
    live_lineage=WORKER_ID,
    live_parent=LEAD_ID,
    live=True,
    state="free",
    open_questions=[],
    children_running=0,
    tree_clean=True,
    claim_head=H1,
    claim_published=True,
    head_published=True,
)


def test_all_checks_true_closes():
    assert decide_close(PASSING) == (None, "closed")


@pytest.mark.parametrize(
    "change, code",
    [
        ({"run_open": False}, "unknown_step"),
        ({"worker_session": None}, "unknown_step"),
        ({"live_lineage": "33333333-3333-4333-8333-333333333333"}, "not_the_worker"),
        ({"recorded_lineage": None}, "not_the_worker"),
        ({"live_parent": "44444444-4444-4444-8444-444444444444"}, "not_worker_of_run"),
        ({"state": "busy"}, "busy"),
        ({"state": "background"}, "background"),
        ({"state": "attention"}, "attention"),
        ({"state": None}, "unknown"),
        ({"open_questions": ["Q-1"]}, "open_question"),
        ({"children_running": 2}, "children_running"),
        ({"tree_clean": False}, "dirty"),
        ({"tree_clean": None}, "git_error"),
        ({"claim_head": None}, "no_claim"),
        ({"claim_published": False}, "claim_unpublished"),
        ({"claim_published": None}, "git_error"),
        ({"head_published": False}, "unpublished_commits"),
    ],
)
def test_each_check_alone_false_refuses_with_its_reason(change, code):
    assert decide_close(replace(PASSING, **change))[0] == code


def test_report_closes_on_a_saved_report_and_never_needs_a_claim():
    report = replace(PASSING, kind="report", claim_head=None, claim_published=None, head_published=None)
    assert decide_close(replace(report, report_ok=False))[0] == "no_report"
    assert decide_close(replace(report, report_ok=True)) == (None, "closed")


def test_a_gone_worker_is_judged_on_its_work_alone():
    gone = replace(PASSING, live=False, live_lineage=None, live_parent=None, state=None, children_running=3)
    assert decide_close(gone) == (None, "closed")
    assert decide_close(replace(gone, open_questions=["D-1"]))[0] == "open_question"
    assert decide_close(replace(gone, tree_clean=False))[0] == "dirty"


def test_a_gone_tree_is_never_dirty_and_its_claim_still_decides():
    gone = replace(PASSING, tree_gone=True, tree_clean=None)
    assert decide_close(gone) == (None, "closed")
    assert decide_close(replace(gone, claim_head=None))[0] == "no_claim"
    assert decide_close(replace(gone, claim_published=False))[0] == "claim_unpublished"
    assert decide_close(replace(gone, claim_published=None))[0] == "git_error"
    code, why = decide_close(replace(gone, head_published=False))
    assert code == "unpublished_commits" and why.startswith("the branch has commits"), "its branch stood in for HEAD"
    report = replace(gone, kind="report", claim_head=None, claim_published=None, head_published=None)
    assert decide_close(replace(report, report_ok=True)) == (None, "closed")
    by_hand = replace(gone, claim_head=None, merged_head=H1, head_at_merge=True)
    assert decide_close(by_hand) == (None, "closed")
    assert decide_close(replace(by_hand, head_at_merge=False))[0] == "unmerged_commits"


@pytest.mark.parametrize(
    "worker, tip",
    [
        ({"pr_state": "merged", "pr_head": H1}, H1),
        ({"pr_state": "open", "pr_head": H1}, None),
        ({"pr_state": "merged", "pr_head": "not a commit"}, None),
        ({"pr_state": "open", "pr_head": H1, "landing": {"how": "commits", "oid": H2}}, H2),
        # The stamp the live rack held on 2026-11-28: no tip kept, but it names the worker's own PR.
        ({"pr_state": "open", "pr_head": H1, "pr_url": PR, "landing": {"how": "pr", "pr": 7, "kept": "branch gone"}}, H1),
        ({"pr_state": "open", "pr_head": H1, "pr_url": PR, "landing": {"how": "pr", "pr": 8, "kept": "branch gone"}}, None),
        ({"pr_state": "open", "pr_head": H1, "pr_url": PR, "landing": {"how": "commits", "kept": "branch gone"}}, None),
        ({"pr_state": "open", "pr_head": H1, "landing": "landed"}, None),
    ],
)
def test_the_delivered_tip_is_a_commit_the_plugin_proved_or_nothing(worker, tip):
    assert delivered_tip(worker) == tip
    assert delivered(worker) is (worker["pr_state"] == "merged" or "landing" in worker)


def test_a_missing_branch_is_never_confused_with_one_that_only_shares_its_prefix():
    git = FakeGit()
    gone = Tree(Path("/repo"), head="refs/heads/lead/x", gone=True)
    git.branches["lead/x/child"] = H2
    assert tree_head(gone, git) == (True, None) and head_is(gone, H1, git) is True
    git.branches["lead/x"] = H2
    assert tree_head(gone, git) == (True, H2) and head_is(gone, H1, git) is False
    assert head_is(None, H1, git) is None


# ── the route ───────────────────────────────────────────────────────────────


@pytest.fixture
def published(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    branch = service.runs.step(run_id, "S1")["branch"]
    publish(fake, branch)
    service.tick()
    assert service.runs.step(run_id, "S1")["state"] == "published"
    return service, fake, lead, run_id, worker, branch


def test_the_route_kills_only_after_every_check_passes(published):
    service, fake, lead, run_id, worker, branch = published
    fake.git.clean = False
    status, body = service.handle("close", {"step": "S1"}, lead)
    assert status == 409 and body["code"] == "dirty" and fake.killed == []
    fake.git.clean = True
    fake.git.tips[branch] = H2  # the remote moved somewhere that does not contain the claim
    assert service.handle("close", {"step": "S1"}, lead)[1]["code"] == "claim_unpublished"
    fake.git.tips[branch] = H1
    body = ok(service.handle("close", {"step": "S1"}, lead))
    assert body["killed"] is True and fake.killed == [worker]
    step = service.runs.step(run_id, "S1")
    assert step["state"] == "closed" and step["close_facts"]["claim"] == H1


def test_an_open_question_or_a_busy_worker_blocks_the_close(published):
    service, fake, lead, run_id, worker, _ = published
    fake.row(
        worker, service.runs.step(run_id, "S1")["worker_lineage"], parent=service.runs.run(run_id)["lead_identity"], state="busy"
    )
    assert service.handle("close", {"step": "S1"}, lead)[1]["code"] == "busy"
    fake.row(worker, service.runs.step(run_id, "S1")["worker_lineage"], parent=service.runs.run(run_id)["lead_identity"])
    service.runs.ask(run_id, "S1", worker, "which?", blocking=True)
    assert service.handle("close", {"step": "S1"}, lead)[1]["code"] == "open_question"
    assert fake.killed == []


def test_a_name_reused_by_another_agent_is_never_killed(published):
    service, fake, lead, run_id, worker, _ = published
    fake.row(worker, "55555555-5555-4555-8555-555555555555", parent=service.runs.run(run_id)["lead_identity"])
    status, body = service.handle("close", {"step": "S1"}, lead)
    assert status == 409 and body["code"] == "not_the_worker" and fake.killed == []


def test_only_the_runs_lead_may_close(published):
    service, fake, _, _, worker, _ = published
    fake.row("vc-9", "66666666-6666-4666-8666-666666666666")
    assert service.handle("close", {"step": "S1"}, "vc-9")[0] == 409, "a session that leads nothing"
    assert service.handle("close", {"step": "S1"}, worker)[0] == 409, "the worker cannot close itself"
    assert fake.killed == []


# ── a question with an assumption (2026-11-28: it held the close until the operator answered) ──


def escalate(service, lead, **how) -> str:
    return ok(service.handle("escalate", {"title": "Opus instead of Fable for S1?", "steps": ["S1"], **how}, lead))["key"]


def test_a_question_with_an_assumption_never_holds_the_close(published):
    service, fake, lead, run_id, worker, _ = published
    key = escalate(service, lead, blocking=False, assume="it runs on Opus and the lead reviews it")
    body = ok(service.handle("close", {"step": "S1"}, lead))
    assert body["killed"] is True and [row["key"] for row in service.inbox.open_rows(run_id)] == [key]
    service.inbox.answer(key, "text", "no: redo it on Fable")
    assert service.runs.step(run_id, "S1")["state"] == "reopened", "the answer still counts after the close"


def test_a_blocking_decision_still_holds_the_close(published):
    service, fake, lead, _, _, _ = published
    key = escalate(service, lead, blocking=True)
    assert service.handle("close", {"step": "S1"}, lead)[1] == {
        "ok": False,
        "code": "open_question",
        "error": f"open questions: {key}",
    }
    assert fake.killed == []


# ── a gone tree (lead/close.py § A GONE TREE, § DELIVERED) ───────────────────────


def test_a_merged_step_closes_after_the_harbor_cleaned_its_tree_and_branch(published):
    service, fake, lead, run_id, worker, branch = published
    fake.worktree.worker(branch)["pr_state"] = "merged"
    clean_up(fake, branch)
    body = ok(service.handle("close", {"step": "S1"}, lead))
    assert body["killed"] is True and fake.killed == [worker]
    record = service.runs.step(run_id, "S1")["close_facts"]
    assert record["claim"] == H1 and record["tree"] == "gone" and record["delivered"] == "ready"
    assert not any("status" in argv for argv in fake.git.calls), "no tree was left to ask"


def test_a_landing_stamp_closes_a_step_whose_pr_never_read_merged(published):
    """The row the live rack held on 2026-11-28: PR merged and cleaned up, `pr_state` still `open`."""
    service, fake, lead, run_id, _, branch = published
    fake.worktree.worker(branch)["landing"] = {"how": "pr", "pr": 7, "branch": branch, "kept": "branch gone"}
    clean_up(fake, branch)
    assert "  landed" in ok(service.handle("status", {}, lead))["text"]
    ok(service.handle("close", {"step": "S1"}, lead))
    assert service.runs.step(run_id, "S1")["state"] == "closed"


def test_a_gone_tree_whose_claim_reached_nothing_is_refused(published):
    service, fake, lead, _, _, branch = published
    clean_up(fake, branch)  # the PR is open, its branch deleted, nothing merged
    assert service.handle("close", {"step": "S1"}, lead)[1]["code"] == "claim_unpublished"
    fake.worktree.worker(branch)["landing"] = {"how": "pr", "pr": 8, "kept": "branch gone"}
    assert service.handle("close", {"step": "S1"}, lead)[1]["code"] == "claim_unpublished", "another PR's stamp, no tip"
    assert fake.killed == []


def test_a_gone_tree_with_its_branch_still_pushed_closes_on_the_claim(published):
    service, fake, lead, _, worker, branch = published
    clean_up(fake, branch)
    fake.git.tips[branch] = H1  # the operator removed the tree by hand: the PR is open, the branch still pushed
    ok(service.handle("close", {"step": "S1"}, lead))
    assert fake.killed == [worker]


def test_a_branch_left_behind_stands_in_for_the_gone_trees_head(published):
    service, fake, lead, _, _, branch = published
    fake.worktree.worker(branch)["pr_state"] = "merged"
    clean_up(fake, branch, keep_branch=H2)  # commits after the claim, pushed nowhere
    status, body = service.handle("close", {"step": "S1"}, lead)
    assert status == 409 and body["code"] == "unpublished_commits" and body["error"].startswith("the branch has commits")
    assert fake.killed == []
    fake.git.branches[branch] = H1
    ok(service.handle("close", {"step": "S1"}, lead))


def test_gone_is_gits_answer_never_the_plugins_silence(published):
    service, fake, lead, _, worker, branch = published
    fake.git.worktrees[branch] = fake.worktree.trees.pop(branch)["path"]  # the plugin lists nothing; git does
    fake.git.clean = False
    assert service.handle("close", {"step": "S1"}, lead)[1]["code"] == "dirty", "the tree git found is still asked"
    fake.git.clean = True
    fake.git.fail_worktrees = True
    assert service.handle("close", {"step": "S1"}, lead)[1]["code"] == "git_error", "an unread list is not a gone tree"
    assert fake.killed == []
    fake.git.fail_worktrees = False
    ok(service.handle("close", {"step": "S1"}, lead))
    assert fake.killed == [worker]


def test_a_step_published_by_hand_closes_after_its_tree_is_cleaned(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker_appears(service, fake, lead, "S1", run_id)
    branch = service.runs.step(run_id, "S1")["branch"]
    fake.worktree.worker(branch).update(pr_url=PR, pr_state="merged", pr_head=H1)
    clean_up(fake, branch, keep_branch=H2)
    assert service.handle("close", {"step": "S1"}, lead)[1]["code"] == "unmerged_commits"
    del fake.git.branches[branch]
    body = ok(service.handle("close", {"step": "S1"}, lead))
    assert body["delivered"] == "by hand" and service.runs.step(run_id, "S1")["close_facts"]["tree"] == "gone"


def test_a_step_abandoned_over_its_gone_tree_closes_once_its_work_is_on_the_base(published):
    service, fake, lead, run_id, worker, branch = published
    clean_up(fake, branch)
    fake.drop(worker)
    ok(service.handle("abandon", {"step": "S1", "reason": "close refused: git could not read the worktree"}, lead))
    status, body = service.handle("close", {"step": "S1"}, lead)
    assert status == 409 and "abandoned" in body["error"], "nothing merged: it stays abandoned"
    fake.worktree.worker(branch)["pr_state"] = "merged"
    body = ok(service.handle("close", {"step": "S1"}, lead))
    assert body["killed"] is False and body["delivered"] == "ready"
    assert service.runs.step(run_id, "S1")["state"] == "closed"
