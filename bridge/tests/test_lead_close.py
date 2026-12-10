"""The verified close (lead/close.py): the truth table, then the route doing it for real."""

from dataclasses import replace

import pytest
import json

from lead_fakes import H1, H2, build, worker_appears, launch_and_start, ok, publish

from tldrack.lead.close import BY_HAND, CloseFacts, decide_close, merge_proof, read_pr, verify_merge

LEAD_ID = "11111111-1111-4111-8111-111111111111"
WORKER_ID = "22222222-2222-4222-8222-222222222222"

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
    assert service.handle("close", {"step": "S1"}, "vc-9")[0] == 403, "a session with no lead key"
    assert service.handle("close", {"step": "S1"}, worker)[0] == 403, "the worker cannot close itself: it holds no lead key"
    assert fake.killed == []


# ── merge evidence (lead/close.py § MERGE EVIDENCE) ─────────────────────────

AUTO = replace(PASSING, kind="change", merge_mode="auto")


@pytest.mark.parametrize(
    "check, override, code",
    [
        ("merged", False, None),
        ("open", False, "pr_open"),
        ("open", True, None),
        ("closed", False, "pr_closed"),
        ("closed", True, "pr_closed"),
        ("not_the_steps", True, "not_the_steps"),
        ("not_the_claim", True, "not_the_claim"),
        ("no_pr", True, "no_pr"),
        ("unknown", True, "merge_unknown"),
        (None, True, "merge_unknown"),
    ],
)
def test_auto_merge_closes_a_change_only_on_a_verified_merge_and_the_override_passes_open_alone(check, override, code):
    facts = replace(AUTO, merge_check=check, open_pr_override=override)
    assert decide_close(facts)[0] == code
    by_hand = replace(facts, claim_head=None, claim_published=None, head_published=None, merged_head=H1, head_at_merge=True)
    assert decide_close(by_hand)[0] == code, "the by-hand door passes the same guard"


def test_the_guard_runs_after_every_other_check_and_never_under_manual():
    assert decide_close(replace(AUTO, merge_check="open", tree_clean=False))[0] == "dirty"
    assert decide_close(replace(AUTO, merge_check="open", state="busy"))[0] == "busy"
    assert decide_close(replace(AUTO, merge_mode="manual", merge_check="open")) == (None, "closed")
    assert decide_close(replace(AUTO, merge_mode="manual", merge_check=None)) == (None, "closed")
    report = replace(AUTO, kind="report", report_ok=True, merge_check="open")
    assert decide_close(report) == (None, "closed"), "a report has no PR to merge"
    code, why = decide_close(replace(AUTO, merge_check="open", merge_why="PR 7 is open, not merged"))
    assert code == "pr_open" and "lead merge" in why and "--open-pr" in why


def pr(**over):
    view = {
        "number": 7,
        "url": "https://github.com/o/r/pull/7",
        "state": "MERGED",
        "headRefName": "lead/b",
        "headRefOid": H1,
        "baseRefName": "main",
        "mergeCommit": {"oid": "d" * 40},
    }
    return read_pr(json.dumps({**view, **over}))


@pytest.mark.parametrize(
    "view, verdict",
    [
        (pr(), "merged"),
        (pr(state="OPEN", mergeCommit=None), "open"),
        (pr(state="CLOSED", mergeCommit=None), "closed"),
        (pr(state="WEIRD"), "unknown"),
        (pr(headRefName="lead/other"), "not_the_steps"),
        (pr(baseRefName="release"), "not_the_steps"),
        (pr(headRefOid=H2), "not_the_claim"),
        (pr(headRefOid=None), "not_the_claim"),
        (None, "unknown"),
    ],
)
def test_verify_merge_reads_the_steps_own_pr_its_base_and_its_head(view, verdict):
    assert verify_merge(view, branch="lead/b", base="main", head=H1)[0] == verdict


def test_read_pr_takes_only_a_pr():
    assert read_pr("not json") is None and read_pr("[]") is None and read_pr('{"number": "7"}') is None
    assert pr()["commit"] == "d" * 40 and pr(mergeCommit=None)["commit"] is None


def test_merge_proof_is_a_merged_record_or_a_by_hand_close_from_before_the_rule():
    record = {"pr": 7, "url": "https://github.com/o/r/pull/7", "head": H1, "commit": None, "at": 1.0}
    assert merge_proof({"kind": "change", "merged": record})["by"] == "lead merge", "a merge the bridge made"
    assert merge_proof({"kind": "ship", "merged": {**record, "by": "close"}})["by"] == "close", "the legacy kind too"
    assert merge_proof({"kind": "report", "merged": record}) is None
    assert merge_proof({"kind": "change", "merged": {**record, "head": "nope"}}) is None
    historical = {"claim": None, "delivered": BY_HAND, "merged_head": H1, "at": 1.0}
    assert merge_proof({"kind": "change", "close_facts": historical})["head"] == H1
    assert merge_proof({"kind": "change", "close_facts": {**historical, "merge": "unknown"}}) is None, "a new record needs GitHub"
    assert merge_proof({"kind": "change", "close_facts": {"claim": H1, "delivered": "ready", "at": 1.0}}) is None


# ── merge evidence, the route ───────────────────────────────────────────────


def auto(service, lead):
    ok(service.handle("merge-mode", {"lead": lead, "merge": "auto"}, None))


def test_a_refused_merge_then_a_close_on_the_green_open_pr_leaves_the_worker_alive(published):
    """The night of the fault: `lead merge` refused (a blocked base), then `lead close` on the green PR."""
    service, fake, lead, run_id, worker, branch = published
    auto(service, lead)
    fake.gh.open_pr(branch)["mergeStateStatus"] = "BLOCKED"
    assert service.handle("merge", {"step": "S1"}, lead)[1]["code"] == "blocked"
    status, body = service.handle("close", {"step": "S1"}, lead)
    assert status == 409 and body["code"] == "pr_open" and "--open-pr" in body["error"]
    assert fake.killed == [] and worker in {r["session"] for r in fake.rows}
    step = service.runs.step(run_id, "S1")
    assert step["state"] == "published" and step["merged"] is None
    assert service.state_view()["runs"][0]["steps"][0]["merge_proof"] is None


@pytest.mark.parametrize(
    "change, code",
    [
        ({"headRefName": "lead/someone-else"}, "not_the_steps"),
        ({"baseRefName": "release"}, "not_the_steps"),
        ({"state": "CLOSED"}, "pr_closed"),
        ({"state": "MERGED", "headRefOid": H2}, "not_the_claim"),
    ],
)
def test_the_override_never_passes_a_pr_that_is_not_open_or_not_the_steps(published, change, code):
    service, fake, lead, run_id, _, branch = published
    auto(service, lead)
    fake.gh.open_pr(branch).update(change)
    status, body = service.handle("close", {"step": "S1", "open_pr": True}, lead)
    assert status == 409 and body["code"] == code and fake.killed == []


def test_a_gh_that_cannot_say_refuses(published):
    service, fake, lead, *_ = published
    auto(service, lead)
    fake.gh.pr = {}
    status, body = service.handle("close", {"step": "S1", "open_pr": True}, lead)
    assert status == 409 and body["code"] == "merge_unknown" and fake.killed == []


def test_open_pr_closes_records_the_override_and_proves_nothing(published):
    service, fake, lead, run_id, worker, branch = published
    auto(service, lead)
    fake.gh.open_pr(branch)
    assert service.handle("close", {"step": "S1", "open_pr": "yes"}, lead)[1]["code"] == "pr_open", "only a real true"
    body = ok(service.handle("close", {"step": "S1", "open_pr": True}, lead))
    assert body["killed"] is True and body["merged"] is False and "note" in body and fake.killed == [worker]
    step = service.runs.step(run_id, "S1")
    assert step["state"] == "closed" and step["merged"] is None
    assert step["close_facts"]["open_pr"] is True and step["close_facts"]["merge"] == "open"
    assert step["close_facts"]["pr"] == "https://github.com/o/r/pull/7"
    assert any(e["kind"] == "closed" and e["detail"].get("open_pr") for e in service.runs.history(run_id))


def test_a_pr_the_operator_merged_on_github_closes_with_its_proof(published):
    service, fake, lead, run_id, worker, branch = published
    auto(service, lead)
    fake.gh.open_pr(branch)["state"] = "MERGED"
    fake.gh.pr["mergeCommit"] = {"oid": "d" * 40}
    body = ok(service.handle("close", {"step": "S1"}, lead))
    assert body["merged"] is True and fake.killed == [worker]
    step = service.runs.step(run_id, "S1")
    assert step["merged"]["head"] == H1 and step["merged"]["by"] == "close" and step["merged"]["commit"] == "d" * 40
    assert step["merged"]["branch"] == branch and step["merged"]["base"] == "main"
    assert service.state_view()["runs"][0]["steps"][0]["merge_proof"]["url"] == "https://github.com/o/r/pull/7"


def test_a_merge_the_bridge_made_is_its_own_proof_and_github_is_not_asked_again(published):
    service, fake, lead, run_id, _, branch = published
    auto(service, lead)
    fake.gh.open_pr(branch)
    ok(service.handle("merge", {"step": "S1"}, lead))
    asked = len(fake.gh.calls)
    body = ok(service.handle("close", {"step": "S1"}, lead))
    assert body["merged"] is True and len(fake.gh.calls) == asked
    assert service.runs.step(run_id, "S1")["merged"]["by"] == "lead merge"


def test_manual_closes_an_open_pr_as_before_without_asking_github(published):
    service, fake, lead, run_id, worker, branch = published
    fake.gh.open_pr(branch)
    body = ok(service.handle("close", {"step": "S1"}, lead))
    assert body["merged"] is False and fake.killed == [worker] and fake.gh.calls == []
    assert service.runs.step(run_id, "S1")["close_facts"]["merge"] == "unasked"
