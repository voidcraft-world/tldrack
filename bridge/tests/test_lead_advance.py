"""The opt-in LEAD batch uses the same CLI, keys, NEXT, spawn and verified close as the lead."""

import json

import click
import pytest

from lead_fakes import H2, build, launch_and_start, ok, publish, worker_appears
from test_lead_plan import Planned, base
from test_lead_restart import cli as cli, raw, run_cli
from tldrack import plan_doc, plan_file, plan_page
from tldrack.plans import PlanStore
from tldrack.lead import cli as lead_cli
from tldrack.lead import keys
from tldrack.lead.close import merge_proof


def test_preview_spends_no_slot_and_apply_rechecks_order_run_and_limits(cli, monkeypatch):
    service, fake, wire, _ = cli
    lead, run = launch_and_start(service, fake, parallel=2)
    monkeypatch.setenv(keys.CONVERSATION_ENV, fake.conversations[lead])
    preview = run_cli("advance", "--json")
    assert preview.exit_code == 0, preview.output
    choices = json.loads(preview.output)["actions"]
    assert choices == [{"verb": "spawn", "step": "S1"}, {"verb": "spawn", "step": "S2"}]
    assert wire.paths() == ["/lead/advance"]
    assert "preview: spawn S1, spawn S2" in run_cli("advance").output
    assert raw(service, "advance", {}, None, None, None)[0] == 403
    for choice in (choices[1], {"verb": "merge", "step": "S1"}, {**choices[0], "respawn": True}):
        assert service.handle("advance", {"apply": run, "action": choice}, lead)[0] == 409
    assert run_cli("advance", "--apply", "other").exit_code == 1
    assert run_cli("advance", "--apply", run, "--limit", "0").exit_code == 2
    assert run_cli("advance", "--apply", run, "--json").exit_code == 2
    assert not fake.worktree.creates
    result = run_cli("advance", "--apply", run, "--limit", "1")
    assert result.exit_code == 0 and "action limit reached" in result.output, result.output
    assert service.handle("advance", {"apply": run, "action": choices[0]}, lead)[0] == 409
    result = run_cli("advance", "--apply", run)
    assert result.exit_code == 0 and "spawn S2" in result.output and "working" in result.output, result.output
    assert len(fake.worktree.creates) == 2 and service.runs.step(run, "S3")["state"] == "pending"
    assert "/plan/mine" not in wire.paths()


def test_status_alone_delivers_news_and_a_hold_defeats_a_stale_preview(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run = launch_and_start(service, fake)
    service.runs.event(run, "blocked", "S1", {})
    assert "unread" in ok(service.handle("advance", {}, lead))["reason"]
    assert service.runs.unwoken(run)
    ok(service.handle("status", {}, lead))
    choice = ok(service.handle("advance", {}, lead))["actions"][0]
    service.runs.hold(run, by="operator", reason="pause")
    assert not ok(service.handle("advance", {}, lead))["actions"]
    assert service.handle("advance", {"apply": run, "action": choice}, lead)[0] == 409
    assert not fake.worktree.creates


def test_plan_needs_its_explicit_ready_step_and_a_fresh_push(tmp_path):
    plan = Planned(tmp_path)
    plan.add()

    def preview():
        return ok(plan.service.handle("advance", {}, plan.lead))

    assert preview()["actions"] == []
    plan_doc.step_of(plan.plan, "2.1")["after"] = []
    plan.push()
    action = preview()["actions"][0]
    assert preview()["plan"] is True
    request = {"apply": plan.run_id, "action": action}
    assert plan.service.handle("advance", request, plan.lead)[0] == 409
    plan_doc.step_of(plan.plan, "2.1")["gate"] = "operator"
    plan.push()
    assert plan.service.handle("advance", {**request, "plan_current": True}, plan.lead)[0] == 409
    assert not plan.fake.worktree.creates
    plan.service.bridge.plan_for_path = lambda path: None
    assert preview()["reason"] == "missing plan mirror"


def published(cli, monkeypatch):
    service, fake, _, _ = cli
    lead, run = launch_and_start(service, fake, steps=("S1",))
    monkeypatch.setenv(keys.CONVERSATION_ENV, fake.conversations[lead])
    step = {"id": "S2", "title": "two", "brief": "b", "after": ["S1"]}
    ok(service.handle("step", {"steps": [step]}, lead))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker_appears(service, fake, lead, "S1", run)
    branch = service.runs.step(run, "S1")["branch"]
    publish(fake, branch)
    fake.gh.open_pr(branch)
    service.tick()
    ok(service.handle("status", {}, lead))
    return lead, run, branch


def test_the_pr_must_have_merged_the_claim_even_on_manual_merge(cli, monkeypatch):
    service, fake, _, _ = cli
    lead, run, branch = published(cli, monkeypatch)
    assert ok(service.handle("advance", {}, lead))["actions"] == []
    fake.worktree.worker(branch)["pr_state"] = "merged"
    assert ok(service.handle("advance", {}, lead))["actions"] == [{"verb": "close", "step": "S1"}]
    for edits in ({}, {"state": "MERGED", "headRefOid": H2}):
        fake.gh.pr.update(edits)
        result = run_cli("advance", "--apply", run)
        assert result.exit_code == 1 and "verified merge" in result.output, result.output
        assert service.runs.step(run, "S1")["state"] == "published"
        assert service.runs.step(run, "S2")["state"] == "pending"


def test_wait_silently_closes_a_verified_merge_starts_the_dependent_and_hands_back_next_event(cli, monkeypatch):
    service, fake, wire, _ = cli
    lead, run, branch = published(cli, monkeypatch)
    fake.drop(lead)
    fake.worktree.worker(branch)["pr_state"] = "merged"
    fake.gh.pr.update(state="MERGED", mergeCommit={"oid": "d" * 40})
    service.tick()
    assert [e["kind"] for e in service.runs.unwoken(run)] == ["merged"]

    def wake(path, body=None, **kwargs):
        if path == "/lead/wait" and body.get("advanced"):
            service.runs.event(run, "blocked", "S2", {})
        return wire(path, body, **kwargs)

    monkeypatch.setattr(lead_cli, "bridge_call", wake)
    monkeypatch.setattr(lead_cli, "WAIT_SLICE", 0.01)
    assert run_cli("wait", "--advance", run, "--json").exit_code == 2
    assert run_cli("wait", "--advance", "wrong").exit_code == 1
    result = run_cli("wait", "--advance", run, "--timeout", "1")
    assert result.exit_code == 0, result.output
    assert "close S1" in result.output and "spawn S2" in result.output, result.output
    assert merge_proof(service.runs.step(run, "S1"))
    assert service.runs.step(run, "S2")["state"] == "spawning"
    assert [e["kind"] for e in service.runs.unwoken(run)] == ["blocked"]
    assert result.output.count("<rack-wake") == 1
    assert "/lead/status" not in wire.paths()


@pytest.mark.parametrize("gate", [False, True])
def test_plan_is_pushed_before_each_action_and_reconciled_after_it(cli, monkeypatch, tmp_path, gate):
    service, fake, wire, _ = cli
    lead = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    monkeypatch.setenv(keys.CONVERSATION_ENV, fake.conversations[lead])
    mirror = PlanStore(tmp_path / "plans")
    service.bridge.plan_for_path = mirror.plan_for_path
    plan, path = base(), tmp_path / "plan.html"
    following = plan_doc.step_of(plan, "2.2")
    following.pop("gate")
    following["after"] = ["2.1"]

    def push(path, plan, page):
        mirror.put(str(path), plan, page)
        return True

    push(path, plan, plan_page.new_page(plan))
    monkeypatch.setattr(lead_cli, "mine", lambda: str(path))
    monkeypatch.setattr(lead_cli, "tell_rack", push)
    start = {"title": "T", "plan_text": json.dumps(plan), "plan_path": str(path)}
    run = ok(service.handle("start", start, lead))["run"]
    ok(service.handle("step", {"id": "S1", "title": "task", "brief": "do it", "plan_step": "2.1"}, lead))
    # No local plan file yet: no start, even with a perfectly good mirror.
    assert run_cli("advance", "--apply", run).exit_code == 1
    assert not fake.worktree.creates
    if gate:
        plan_doc.step_of(plan, "2.1")["gate"] = "operator"
    path.write_text(plan_page.new_page(plan), encoding="utf-8")
    result = run_cli("advance", "--apply", run)
    if gate:
        assert result.exit_code == 1 and "NEXT changed" in result.output, result.output
        assert not fake.worktree.creates
    else:
        assert result.exit_code == 0 and "spawn S1" in result.output, result.output
        assert plan_doc.step_of(plan_file.read_plan(path), "2.1")["state"] == "doing"
        assert "/lead/state" in wire.paths()
        # Before a PR merges, even a legitimate manual close cannot release the next plan step.
        following = {"id": "S2", "title": "next", "brief": "next", "plan_step": "2.2", "after": ["S1"]}
        ok(service.handle("step", following, lead))
        worker_appears(service, fake, lead, "S1", run)
        branch = service.runs.step(run, "S1")["branch"]
        publish(fake, branch)
        fake.gh.open_pr(branch)
        service.tick()
        ok(service.handle("status", {}, lead))
        ok(service.handle("close", {"step": "S1"}, lead))
        with pytest.raises(click.ClickException, match="still open after close"):
            lead_cli.reconcile_plan(expected_run=run)
        fake.drop(lead)
        fake.worktree.worker(branch)["pr_state"] = "merged"
        fake.gh.pr.update(state="MERGED")
        service.tick()
        result = run_cli("advance", "--apply", run)
        assert result.exit_code == 0, result.output
        assert plan_doc.step_of(plan_file.read_plan(path), "2.1")["state"] == "done", result.output
        assert service.runs.step(run, "S2")["state"] == "spawning", result.output


def test_newer_wait_no_longer_authorizes_the_older_batch(cli, monkeypatch):
    service, fake, wire, _ = cli
    lead, run, branch = published(cli, monkeypatch)
    fake.drop(lead)
    fake.worktree.worker(branch)["pr_state"] = "merged"
    fake.gh.pr.update(state="MERGED")
    service.tick()

    def new_wait(path, body=None, **kwargs):
        if path == "/lead/advance" and "apply" in body:
            assert service._arm(run, "next-waiter", True)
        return wire(path, body, **kwargs)

    monkeypatch.setattr(lead_cli, "bridge_call", new_wait)
    monkeypatch.setattr(lead_cli, "WAIT_SLICE", 0.01)
    result = run_cli("wait", "--advance", run, "--timeout", "1")
    assert result.exit_code == 1 and "newer wait" in result.output, result.output
    assert service.runs.step(run, "S1")["state"] == "published"
    assert service.runs.wait_cursor(run) == 0


def test_a_hold_during_the_github_check_saves_the_worker(cli, monkeypatch):
    service, fake, _, _ = cli
    _, run, branch = published(cli, monkeypatch)
    fake.worktree.worker(branch)["pr_state"] = "merged"
    fake.gh.pr.update(state="MERGED")
    check = service.bridge.gh

    def pause(*args, **kwargs):
        service.runs.hold(run, by="operator", reason="stop before closing")
        return check(*args, **kwargs)

    monkeypatch.setattr(service.bridge, "gh", pause)
    result = run_cli("advance", "--apply", run)
    assert result.exit_code == 1 and "unheld" in result.output, result.output
    assert service.runs.step(run, "S1")["state"] == "published"


def test_a_closed_unverified_dependency_never_releases_a_new_start(cli, monkeypatch):
    service, fake, _, _ = cli
    lead, run, branch = published(cli, monkeypatch)
    ok(service.handle("close", {"step": "S1"}, lead))
    fake.worktree.worker(branch)["pr_state"] = "merged"
    assert "needs proof" in run_cli("advance", "--apply", run).output
    service.runs.event(run, "merged", "S1")
    assert "needs verification" in run_cli("advance", "--apply", run).output
    assert service.runs.step(run, "S2")["state"] == "pending"


def test_no_followups_retries_or_extra_actions_when_next_requires_judgment(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run = launch_and_start(service, fake)
    service.runs.update_step(run, "S1", state="failed")
    assert not ok(service.handle("advance", {}, lead))["actions"]
    service.runs.update_step(run, "S1", state="reopened")
    assert "follow-up" in ok(service.handle("advance", {}, lead))["reason"]
    service.runs.event(run, "ready", "S1")
    assert "unread" in ok(service.handle("advance", {}, lead))["reason"]
    service._route_wait(service.runs.run(run), service.runs.step(run, "S1"), "no available profile")
    assert "decision" in ok(service.handle("advance", {}, lead))["reason"]


def test_a_queued_tell_keeps_other_work_from_starting(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, _ = launch_and_start(service, fake)
    ok(service.handle("spawn", {"step": "S1"}, lead))
    ok(service.handle("tell", {"step": "S1", "text": "pause and read the plan", "from": "the operator"}, lead))
    assert ok(service.handle("advance", {}, lead))["reason"] == "queued tell"
