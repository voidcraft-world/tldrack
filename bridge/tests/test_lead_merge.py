"""A lead's merge setting and `lead merge` (lead/runs.py § THE MERGE SETTING, lead/merge.py): the default, the
operator's flip over the lead surface, what the lead hears and reads in `lead status`, and the bridge's own
checks before it merges a step's pull request."""

import json
import threading
from dataclasses import replace
from types import SimpleNamespace
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

import pytest
from click.testing import CliRunner
from dev_page import DEV_SETTINGS
from lead_fakes import H1, H2, build, launch_and_start, ok, publish, worker_appears

from tldrack import main as main_module
from tldrack.decision_secret import DecisionSecret
from tldrack.icons import SessionIconStore
from tldrack.lead import cli as lead_cli
from tldrack.lead.close import GIT_TIMEOUT
from tldrack.lead.keys import NO_KEY
from tldrack.lead.merge import (
    BACKOFF,
    CLI_SLACK,
    GH_NO_TIME,
    GH_TIMEOUT,
    MERGE_ATTEMPTS,
    MERGE_BUDGET,
    MERGE_CLI_TIMEOUT,
    MERGE_DEADLINE,
    METHOD_GIT_CALLS,
    MergeFacts,
    checks_of,
    decide_merge,
    gets_checks,
    gh_fits,
    habit,
    merge_fits,
    retry_wait,
    retryable,
    transient,
)
from tldrack.lead.runs import CI_NOT_STARTED, ci_overlay, next_actions
from tldrack.main import ShutdownControl, StatusStore, build_status_handler
from tldrack.models import SessionModelStore
from tldrack.profiles import Profile, ProfileRegistry
from tldrack.rack_db import RackDb


def flip(service, lead, merge):
    """The pane toggle: the operator's page names the lead, and no pane of its own."""
    return ok(service.handle("merge-mode", {"lead": lead, "merge": merge}, None))


def launch(service):
    return ok(service.handle("launch", {"profile": "auto"}, None))["session"]


# ── the setting ──────────────────────────────────────────────────────────────


def test_a_new_lead_is_manual_until_the_operator_sets_one_then_takes_the_last_value_set(tmp_path):
    service, _fake, _ = build(tmp_path)
    first = launch(service)
    assert service.merge_view(first)["merge"] == "manual", "before the operator ever sets one"
    assert flip(service, first, "auto")["merge"] == "auto"
    second = launch(service)
    assert service.merge_view(second)["merge"] == "auto", "the value the operator last set on any lead"
    flip(service, second, "manual")
    third = launch(service)
    assert service.merge_view(third)["merge"] == "manual"
    assert service.merge_view(first)["merge"] == "auto", "a flip changes its own lead only"


def test_the_setting_is_read_and_set_over_the_lead_surface(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    fake.row("vc-7", "77777777-7777-4777-8777-777777777777")
    view = service.merge_view(lead)
    assert view == {
        "session": lead,
        "lead": True,
        "run": run_id,
        "merge": "manual",
        "states": view["states"],
        # The MAX WORKERS stepper's facts (runs.py § THE WORKER CEILING): test_lead_ceiling.py.
        "ceiling": 3,
        "ceiling_max": 8,
        "run_cap": 3,
        "worker_live": 0,
    }
    assert set(view["states"]) == {"auto", "manual"} and view["states"]["auto"]["label"] == "AUTO-MERGE"
    assert service.merge_view("vc-7") == {"session": "vc-7", "lead": False}, "a worker's or any other pane draws nothing"
    assert service.merge_view("gone") == {"session": "gone", "lead": False}

    assert flip(service, lead, "auto")["merge"] == "auto"
    assert service.state_view()["runs"][0]["merge"] == "auto"
    assert service.row_fields({"session": lead})["lead"]["merge"] == "auto"
    assert any(e["kind"] == "merge_mode" and e["detail"] == {"merge": "auto"} for e in service.runs.history(run_id))

    refused = service.handle("merge-mode", {"lead": lead, "merge": "manual"}, lead)
    assert refused[0] == 403 and "operator" in refused[1]["error"], "a lead never flips its own setting"
    assert service.handle("merge-mode", {"lead": "vc-7", "merge": "auto"}, None)[0] == 404
    assert service.handle("merge-mode", {"lead": lead, "merge": "sometimes"}, None)[0] == 400
    assert service.handle("merge-mode", {"merge": "auto"}, None)[0] == 400
    assert service.merge_view(lead)["merge"] == "auto"


def test_adopt_keeps_the_runs_value(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    flip(service, lead, "auto")
    fake.drop(lead)
    fresh = launch(service)
    flip(service, fresh, "manual")
    ok(service.handle("adopt", {"run": run_id}, fresh))
    assert service.merge_view(fresh) == {**service.merge_view(fresh), "run": run_id, "merge": "auto"}


def test_the_hook_line_and_the_status_header_name_the_setting(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, _run_id = launch_and_start(service, fake, steps=("S1",))
    service.tick()
    assert "Merge setting: MANUAL-MERGE" in service.hook_prompt(lead)
    assert "\nmerge: manual · " in ok(service.handle("status", {}, lead))["text"]
    flip(service, lead, "auto")
    line = service.hook_prompt(lead)
    assert "Merge setting: AUTO-MERGE" in line and "Merge setting: MANUAL-MERGE" not in line
    assert "`tldrack lead merge <step>`" in line and "never `gh pr merge` by hand" in line
    status = ok(service.handle("status", {}, lead))
    assert "\nmerge: auto · " in status["text"] and status["merge"] == "auto"


def test_a_lead_with_no_run_reads_its_setting_too(tmp_path):
    service, _fake, _ = build(tmp_path)
    lead = launch(service)
    service.tick()
    assert "\nmerge: manual · " in ok(service.handle("status", {}, lead))["text"]


# ── NEXT ─────────────────────────────────────────────────────────────────────


@pytest.fixture
def green(tmp_path):
    """S1 published with a green PR; S2 follows it."""
    service, fake, clock = build(tmp_path)
    lead = launch(service)
    run_id = ok(service.handle("start", {"title": "T", "plan_text": "# plan"}, lead))["run"]
    ok(service.handle("step", {"steps": [{"id": "S1", "title": "one", "brief": "b"}]}, lead))
    ok(service.handle("step", {"steps": [{"id": "S2", "title": "two", "brief": "b", "after": ["S1"]}]}, lead))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    branch = service.runs.step(run_id, "S1")["branch"]
    publish(fake, branch)
    fake.gh.open_pr(branch)
    service.tick()
    assert service.runs.step(run_id, "S1")["state"] == "published"
    return service, fake, lead, run_id, worker, branch


def test_manual_next_closes_as_before_and_names_what_waits_on_the_operator(green):
    service, _fake, lead, _run_id, _worker, _branch = green
    status = ok(service.handle("status", {}, lead))
    assert {"verb": "close", "step": "S1", "why": "PR open, CI passing"} in status["next"]
    assert not any(a["verb"] == "merge" for a in status["next"])
    assert "  S1 waits for the operator to merge PR 7 (S2 follows it)" in status["text"]


def test_auto_next_merges_then_closes(green):
    service, fake, lead, _run_id, _worker, _branch = green
    flip(service, lead, "auto")
    status = ok(service.handle("status", {}, lead))
    assert {"verb": "merge", "step": "S1", "why": "PR open, CI passing"} in status["next"]
    assert "  merge S1 — PR open, CI passing" in status["text"]
    assert not any(a["verb"] in ("close", "wait") for a in status["next"])
    ok(service.handle("merge", {"step": "S1"}, lead))
    verbs = {(a["verb"], a["step"]) for a in ok(service.handle("status", {}, lead))["next"]}
    assert ("close", "S1") in verbs and ("spawn", "S2") in verbs and ("merge", "S1") not in verbs


def test_next_offers_the_merge_of_a_step_closed_before_it_merged():
    run = {"parallel_max": 3, "spawn_cap": 9, "spawns": 1}
    steps = [{"step_id": "S1", "state": "closed", "branch": "b", "after": [], "kind": "change"}]
    workers = {"b": {"pr_url": "https://github.com/o/r/pull/9", "pr_state": "open", "ci": "none"}}

    def actions(merge):
        return next_actions(run, steps, live={}, workers=workers, parked=set(), questions=[], merge=merge)

    assert [(a["verb"], a["step"]) for a in actions("auto")] == [("merge", "S1"), ("end", None)]
    (wait, end) = actions("manual")
    assert wait["line"] == "S1 waits for the operator to merge PR 9" and end["verb"] == "end"


# ── lead merge ───────────────────────────────────────────────────────────────


def refusal(service, lead, step="S1"):
    status, body = service.handle("merge", {"step": step}, lead)
    assert status == 409, body
    return body


def test_merge_refuses_under_manual_and_never_asks_github(green):
    service, fake, lead, _run_id, _worker, _branch = green
    body = refusal(service, lead)
    assert body["code"] == "manual" and "MANUAL-MERGE" in body["error"] and "toggle" in body["error"]
    assert fake.gh.calls == [] and fake.gh.merges() == []


def test_merge_refuses_a_failing_check_and_names_it(green):
    service, fake, lead, _run_id, _worker, branch = green
    flip(service, lead, "auto")
    fake.gh.open_pr(
        branch,
        checks=[
            {"name": "ci-ok", "status": "COMPLETED", "conclusion": "SUCCESS"},
            {"name": "lint", "status": "COMPLETED", "conclusion": "FAILURE"},
        ],
    )
    body = refusal(service, lead)
    assert body["code"] == "checks_failing" and "lint" in body["error"] and "ci-ok" not in body["error"]
    assert fake.gh.merges() == []


def test_merge_refuses_a_pending_check_and_names_it(green):
    service, fake, lead, _run_id, _worker, branch = green
    flip(service, lead, "auto")
    fake.gh.open_pr(branch, checks=[{"context": "deploy-preview", "state": "PENDING"}])
    body = refusal(service, lead)
    assert body["code"] == "checks_pending" and "deploy-preview" in body["error"] and fake.gh.merges() == []


def test_merge_refuses_a_pull_request_that_is_not_the_steps_own(green):
    service, fake, lead, _run_id, _worker, _branch = green
    flip(service, lead, "auto")
    fake.gh.open_pr("someone/else")
    body = refusal(service, lead)
    assert body["code"] == "not_the_steps" and "someone/else" in body["error"] and fake.gh.merges() == []
    fake.gh.open_pr(_branch, base="release")
    assert refusal(service, lead)["code"] == "not_the_steps", "nor the step's branch into another base"


def test_merge_refuses_a_head_that_is_not_the_tested_commit(green):
    service, fake, lead, _run_id, _worker, branch = green
    flip(service, lead, "auto")
    fake.gh.open_pr(branch, head=H2)  # pushed after `ready`
    assert refusal(service, lead)["code"] == "not_the_claim" and fake.gh.merges() == []


def test_merge_on_the_happy_path_makes_the_steps_after_it_spawnable_at_once(green):
    service, fake, lead, run_id, worker, branch = green
    flip(service, lead, "auto")
    assert service.handle("spawn", {"step": "S2"}, lead)[0] == 409, "S2 waits for S1's merge"
    fake.gh.history = ["e" * 40]
    fake.git.calls.clear()
    body = ok(service.handle("merge", {"step": "S1"}, lead))
    assert body["pr"] == 7 and body["method"] == "merge" and body["spawnable"] == ["S2"]
    assert body["commit"] == "d" * 40 and "lead close S1" in body["next"]
    ((merge,),) = [fake.gh.merges()]
    assert merge == ["gh", "pr", "merge", "7", "--repo", "o/r", "--merge", "--match-head-commit", H1]
    assert not any(flag in argv for argv in fake.gh.calls for flag in ("--admin", "--auto", "--delete-branch"))
    # The worktree plugin has not polled: its record still says open. The bridge's own record says merged.
    assert fake.worktree.worker(branch)["pr_state"] == "open"
    step = service.runs.step(run_id, "S1")
    assert step["merged"]["head"] == H1 and step["merged"]["pr"] == 7
    ok(service.handle("spawn", {"step": "S2"}, lead))

    # The watcher does not announce the merge a second time.
    service.tick()
    assert [e["kind"] for e in service.runs.history(run_id)].count("merged") == 1

    # Then the verified close, even once GitHub has deleted the branch.
    fake.git.tips.pop(branch)
    closed = ok(service.handle("close", {"step": "S1"}, lead))
    assert closed["delivered"] == "ready" and worker in fake.killed
    assert refusal(service, lead)["code"] == "merged", "merged once"


def test_a_refused_merge_on_github_records_nothing(green):
    service, fake, lead, run_id, _worker, _branch = green
    flip(service, lead, "auto")
    fake.gh.refuse_merge = "Head branch was modified. Review and try the merge again."
    status, body = service.handle("merge", {"step": "S1"}, lead)
    assert status == 502 and "Head branch was modified" in body["error"]
    assert service.runs.step(run_id, "S1").get("merged") is None


def test_the_method_is_the_repositorys_habit(green):
    service, fake, lead, _run_id, _worker, _branch = green
    flip(service, lead, "auto")
    fake.gh.history = ["e" * 40, "f" * 40]
    real = fake.git.__class__.__call__  # the history below is squash-merged: one parent each

    def git(argv):
        if "rev-list" in argv:
            oids = argv[argv.index("--parents") + 1 :]
            return 0, "\n".join(f"{oid} {'1' * 40}" for oid in oids)
        return real(fake.git, argv)

    service.bridge.git = git
    body = ok(service.handle("merge", {"step": "S1"}, lead))
    assert body["method"] == "squash" and "--squash" in fake.gh.merges()[0]


# ── checks that never started (lead/merge.py § CHECKS THAT NEVER STARTED) ────

NOT_STARTED = "no checks have started on PR 7, and this repository's pull requests get them: wait, or have its worker push again"


def test_merge_refuses_zero_checks_where_the_repositorys_pull_requests_get_them(green):
    service, fake, lead, _run_id, _worker, branch = green
    flip(service, lead, "auto")
    fake.gh.open_pr(branch, checks=[])
    fake.gh.history = ["e" * 40, "f" * 40]
    body = refusal(service, lead)
    assert body == {"ok": False, "code": "checks_missing", "error": NOT_STARTED} and fake.gh.merges() == []
    (listed,) = [argv for argv in fake.gh.calls if argv[1:3] == ["pr", "list"]]
    assert listed[listed.index("--base") + 1] == "main" and listed[-1] == "mergeCommit,statusCheckRollup"


@pytest.mark.parametrize("history", [[], ["e" * 40]], ids=["no merged PR yet", "merged PRs without checks"])
def test_zero_checks_still_merges_in_a_repository_without_checks(green, history):
    service, fake, lead, _run_id, _worker, branch = green
    flip(service, lead, "auto")
    fake.gh.open_pr(branch, checks=[])
    fake.gh.history, fake.gh.history_checks = history, False
    assert ok(service.handle("merge", {"step": "S1"}, lead))["pr"] == 7
    lists = [argv for argv in fake.gh.calls if argv[1:3] == ["pr", "list"]]
    assert len(lists) == 1, "the habit reuses the read the check made: one `gh pr list` per merge"


def test_zero_checks_refuses_when_gh_cannot_say(green):
    service, fake, lead, _run_id, _worker, branch = green
    flip(service, lead, "auto")
    fake.gh.open_pr(branch, checks=[])
    fake.gh.list_error = "HTTP 503: Service Unavailable"
    body = refusal(service, lead)
    assert body["code"] == "gh_error" and "main's pull requests get checks" in body["error"] and fake.gh.merges() == []


@pytest.fixture
def unstarted(green):
    """S1's PR has no check yet in a repository whose merged PRs all had them."""
    service, fake, lead, run_id, worker, branch = green
    fake.gh.history = ["e" * 40]
    fake.worktree.worker(branch).update(ci="none")
    return service, fake, lead, run_id, worker, branch


@pytest.mark.parametrize("merge", ["auto", "manual"])
def test_status_and_next_name_checks_that_never_started(unstarted, merge):
    service, fake, lead, _run_id, _worker, _branch = unstarted
    flip(service, lead, merge)
    status = ok(service.handle("status", {}, lead))
    assert "PR 7 CI not started" in status["text"] and "CI none" not in status["text"]
    assert "  S1: no checks have started on PR 7 (GitHub Actions down?)" in status["text"]
    assert not any(a["verb"] in ("merge", "close", "wait") for a in status["next"])
    assert [s["ci"] for s in service.state_view()["runs"][0]["steps"] if s["step_id"] == "S1"] == ["pending"], (
        "the schemas' CI enum has no word for it: the page reads pending"
    )


def test_status_still_says_ci_none_where_the_repository_has_no_checks(unstarted):
    service, fake, lead, _run_id, _worker, _branch = unstarted
    fake.gh.history_checks = False
    flip(service, lead, "auto")
    status = ok(service.handle("status", {}, lead))
    assert "PR 7 CI none" in status["text"] and {"verb": "merge", "step": "S1", "why": "PR open, CI none"} in status["next"]


def test_a_failed_history_read_is_not_none_and_is_retried_a_minute_later(unstarted):
    service, fake, lead, _run_id, _worker, _branch = unstarted
    fake.gh.list_error = "HTTP 503"
    assert "PR 7 CI not started" in ok(service.handle("status", {}, lead))["text"], "unknown is never `none`"
    reads = len(fake.gh.calls)
    service.tick()
    assert len(fake.gh.calls) == reads, "a failed read is not repeated every tick"


def ci_events(service, run_id):
    return [e["detail"]["ci"] for e in service.runs.history(run_id, 200) if e["kind"] == "ci"]


@pytest.mark.parametrize("merge", ["auto", "manual"])
def test_no_checks_wakes_the_lead_after_it_already_read_ready(tmp_path, merge):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    flip(service, lead, merge)
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker_appears(service, fake, lead, "S1", run_id)
    branch = service.runs.step(run_id, "S1")["branch"]
    fake.worktree.worker(branch).update(stage="ready", head=H1)
    service.tick()
    ready = service.runs.history(run_id, 1)[0]
    assert ready["kind"] == "ready" and not ok(service.handle("status", {}, lead))["next"]
    fake.typed.clear()

    wait = {"waiter": "after-ready", "slice": 0, "after": ready["id"]}
    if merge == "auto":
        assert ok(service.handle("wait", {**wait, "first": True}, lead))["event"] is None
    else:
        publish(fake, branch, ci="pending")
        service.tick()
        assert fake.typed == []

    publish(fake, branch, ci="none")
    service.tick()
    service.tick()
    if merge == "auto":
        wake = ok(service.handle("wait", wait, lead))
        assert wake["event"] and wake["cursor"] > ready["id"] and "S1 CI none" in wake["text"]
        assert fake.typed == []
    else:
        assert len(fake.typed) == 1 and "S1 CI none" in fake.typed[0][1]
    assert ci_events(service, run_id) == ["none"]
    verb = "merge" if merge == "auto" else "close"
    assert {"verb": verb, "step": "S1", "why": "PR open, CI none"} in ok(service.handle("status", {}, lead))["next"]


def test_no_ci_passing_wake_on_zero_checks(unstarted):
    service, fake, _lead, run_id, _worker, branch = unstarted
    before = ci_events(service, run_id)
    fake.worktree.worker(branch).update(ci="none")
    service.tick()
    assert ci_events(service, run_id) == before


def test_no_ci_passing_wake_from_a_previous_heads_result(green):
    service, fake, lead, run_id, _worker, branch = green
    assert ci_events(service, run_id) == ["passing"], "H1's checks passed"
    worker = fake.worktree.worker(branch)
    # The worker reports H2 ready; the plugin has not pushed it yet, and its reading is still H1's.
    worker.update(head=H2)
    service.tick()
    assert "PR 7 CI pending" in ok(service.handle("status", {}, lead))["text"]
    # Pushed: the PR is at H2, the plugin's reading still H1's (its next read is up to a minute away).
    worker.update(pr_head=H2)
    service.tick()
    assert ci_events(service, run_id) == ["passing"] and "PR 7 CI pending" in ok(service.handle("status", {}, lead))["text"]
    worker.update(ci="pending", ci_head=H2)  # five checks on H2 still running
    service.tick()
    assert ci_events(service, run_id) == ["passing"]
    worker.update(ci="passing")
    service.tick()
    assert ci_events(service, run_id) == ["passing", "passing"], "H2's own result wakes"


def test_ci_overlay_reads_the_current_head_only():
    url = "https://github.com/o/r/pull/7"
    base = {"pr_url": url, "pr_state": "open", "stage": "ready", "head": H1, "pr_head": H1, "ci_head": H1}

    def word(repo_checks=True, **worker):
        return ci_overlay({"b": {**base, **worker}}, lambda _url: repo_checks)["b"]["ci"]

    assert word(ci="passing") == "passing"
    assert word(ci="passing", ci_head=H2) == "pending", "a reading of another head"
    assert word(ci="failing", head=H2) == "pending", "a claim the PR does not carry yet"
    assert word(ci="none") == CI_NOT_STARTED and word(None, ci="none") == CI_NOT_STARTED
    assert word(False, ci="none") == "none"
    assert word(ci="passing", pr_state="merged") == "passing" and word(ci=None) is None


def test_next_holds_a_closed_step_whose_checks_never_started():
    run = {"parallel_max": 3, "spawn_cap": 9, "spawns": 1}
    steps = [{"step_id": "S14", "state": "closed", "branch": "b", "after": [], "kind": "change"}]
    workers = {"b": {"pr_url": "https://github.com/o/r/pull/125", "pr_state": "open", "ci": CI_NOT_STARTED}}
    for merge in ("auto", "manual"):
        (hold, end) = next_actions(run, steps, live={}, workers=workers, parked=set(), questions=[], merge=merge)
        assert hold["line"] == "S14: no checks have started on PR 125 (GitHub Actions down?)" and end["verb"] == "end"


def test_gets_checks_reads_the_merged_history():
    passed = {"statusCheckRollup": [{"name": "ci-ok"}]}
    assert gets_checks([{"statusCheckRollup": []}, passed]) is True
    assert gets_checks([{"statusCheckRollup": []}]) is False and gets_checks([]) is False
    assert gets_checks(None) is None and gets_checks({"x": 1}) is None


# ── the table and its pieces, pure ───────────────────────────────────────────

GOOD = MergeFacts(
    mode="auto",
    kind="change",
    pr_url="https://github.com/o/r/pull/7",
    branch="lead/r-s1",
    base="main",
    claim_head=H1,
    worker_state="free",
    pr={
        "number": 7,
        "state": "OPEN",
        "draft": False,
        "mergeable": "MERGEABLE",
        "merge_state": "CLEAN",
        "head": "lead/r-s1",
        "base": "main",
        "head_sha": H1,
        "checks": {"failing": [], "pending": [], "passing": 1},
    },
    checks={"failing": [], "pending": [], "passing": 1},
)
NO_CHECKS = {"failing": [], "pending": [], "passing": 0}


def pr(**fields):
    return replace(GOOD, pr={**GOOD.pr, **fields})


@pytest.mark.parametrize(
    "facts,code",
    [
        (GOOD, None),
        (replace(GOOD, mode="manual"), "manual"),
        (replace(GOOD, kind="report"), "not_a_change"),
        (replace(GOOD, pr_url=None), "no_pr"),
        (replace(GOOD, pr_url="https://example.com/o/r/pull/7"), "no_pr"),
        (replace(GOOD, pr=None, gh_error="HTTP 401"), "gh_error"),
        (pr(state="CLOSED"), "closed"),
        (pr(draft=True), "draft"),
        (pr(mergeable="CONFLICTING"), "conflicting"),
        (pr(mergeable="UNKNOWN"), "unknown"),
        (pr(merge_state="BLOCKED"), "blocked"),
        (pr(merge_state="BEHIND"), "behind"),
        (replace(GOOD, claim_head=None), "no_claim"),
        (replace(GOOD, worker_state="busy"), "worker_busy"),
        (replace(GOOD, worker_state=None), None),
        (replace(GOOD, checks=NO_CHECKS, repo_checks=False), None),
        (replace(GOOD, checks=NO_CHECKS, repo_checks=True), "checks_missing"),
        (replace(GOOD, checks=NO_CHECKS), "gh_error"),
        (replace(GOOD, checks=NO_CHECKS, repo_checks=True, worker_state="busy"), "checks_missing"),
    ],
)
def test_decide_merge_refuses_on_the_first_missing_fact(facts, code):
    assert decide_merge(facts)[0] == code


def test_checks_name_what_fails_and_what_runs():
    rollup = [
        {"name": "ci-ok", "status": "COMPLETED", "conclusion": "SUCCESS"},
        {"name": "skipped", "status": "COMPLETED", "conclusion": "SKIPPED"},
        {"name": "tests", "status": "IN_PROGRESS"},
        {"context": "legacy", "state": "ERROR"},
    ]
    assert checks_of(rollup) == {"failing": ["legacy"], "pending": ["tests"], "passing": 2}
    assert checks_of(None) == {"failing": [], "pending": [], "passing": 0}


def test_habit_follows_history_within_what_the_repository_allows():
    every = {"mergeCommitAllowed": True, "squashMergeAllowed": True, "rebaseMergeAllowed": True}
    assert habit(every, [2, 2, 1]) == "--merge"
    assert habit(every, [1, 1, 2]) == "--squash"
    assert habit({"rebaseMergeAllowed": True}, [1, 1]) == "--rebase"
    assert habit({"squashMergeAllowed": True}, [2, 2]) == "--squash", "a habit the repository no longer allows yields"
    assert habit(every, []) == "--merge" and habit({}, [2]) is None


# ── transient failures (lead/merge.py § RETRYING A TRANSIENT FAILURE) ──────

GRAPHQL = "GraphQL: Something went wrong while executing your query. Please include `C0DE:1234` when reporting this issue."
BAD_GATEWAY = "HTTP 502: Bad Gateway (https://api.github.com/graphql)"


class ScriptedGh:
    """The fake GitHub with a script in front: per gh verb (`("pr", "merge")`), the answers to give before the
    fake answers. A tuple is an answer, counted in `calls`; a callable is run with the argv and returns one."""

    def __init__(self, gh) -> None:
        self.gh = gh
        self.script: dict[tuple[str, str], list] = {}

    def __call__(self, argv):
        queue = self.script.get(tuple(argv[1:3]))
        if queue:
            answer = queue.pop(0)
            if callable(answer):
                return answer(argv)
            self.gh.calls.append(list(argv))
            return answer
        return self.gh(argv)


@pytest.fixture
def flaky(green):
    """`green` under AUTO-MERGE, its gh behind a script and its sleep moving the service's clock. `then` runs
    once at the next sleep: what changes on GitHub or the pane while the merge waits."""
    service, fake, lead, run_id, worker, branch = green
    flip(service, lead, "auto")
    gh = ScriptedGh(fake.gh)
    service.bridge.gh = gh
    sleeps: list[float] = []
    then: list = []

    def sleep(seconds):
        sleeps.append(seconds)
        service._clock.now += seconds
        while then:
            then.pop(0)()

    service.bridge.sleep = sleep
    return SimpleNamespace(
        service=service, fake=fake, lead=lead, run_id=run_id, worker=worker, branch=branch, gh=gh, sleeps=sleeps, then=then
    )


def view_with(fake, **fields):
    """A `gh pr view` answer of the fake's PR with `fields` changed: one look at a PR GitHub is still working on."""
    return lambda argv: (fake.gh.calls.append(list(argv)), (0, json.dumps({**fake.gh.pr, **fields})))[1]


def merge(f):
    return f.service.handle("merge", {"step": "S1"}, f.lead)


@pytest.mark.parametrize(
    "first,reason",
    [
        ("unknown", "mergeable UNKNOWN"),
        (GRAPHQL, "GraphQL internal error while reading the PR"),
        (BAD_GATEWAY, "HTTP 502 while reading the PR"),
        ("gh: TimeoutExpired", "gh timeout while reading the PR"),
    ],
    ids=["mergeable UNKNOWN", "GraphQL internal error", "HTTP 502", "gh timed out"],
)
def test_a_passing_failure_reading_the_pr_merges_on_a_later_try(flaky, first, reason):
    f = flaky
    answer = view_with(f.fake, mergeable="UNKNOWN") if first == "unknown" else (1, first)
    f.gh.script[("pr", "view")] = [answer, answer]
    body = ok(merge(f))
    assert body["pr"] == 7 and body["tries"] == 3 and f.sleeps == [2.0, 4.0] and body["waited"] == 6
    assert body["retried"] == [f"{reason} ×2"], "the answer says what it waited out"
    assert len(f.fake.gh.merges()) == 1 and f.service.runs.step(f.run_id, "S1")["merged"]["head"] == H1


def test_github_failing_every_merge_ends_in_an_actionable_answer_within_the_deadline(flaky):
    f = flaky
    started = f.service._clock()
    f.gh.script[("pr", "merge")] = [(1, GRAPHQL)] * 20
    status, body = merge(f)
    assert status == 503 and body["code"] == "github_unavailable" and body["exhausted"] is True
    assert body["tries"] == MERGE_ATTEMPTS and "lead merge S1" in body["error"]
    assert "Nothing merged" not in body["error"], "a merge was sent: this command cannot know nothing merged"
    assert "GitHub still showed PR 7 open after a merge that failed" in body["error"]
    assert "asks GitHub first whether it did, and never merges twice" in body["error"]
    assert "Something went wrong" in body["error"]
    assert body["retried"] == [f"GraphQL internal error while merging ×{MERGE_ATTEMPTS}"]
    assert f"after {MERGE_ATTEMPTS} tries over 119s; retried: GraphQL internal error while merging ×8" in body["error"]
    assert f.service._clock() - started <= MERGE_DEADLINE and sum(f.sleeps) <= MERGE_DEADLINE
    assert f.service.runs.step(f.run_id, "S1").get("merged") is None
    # Each merge after the first was sent only once GitHub had said the PR is still open.
    merges = [i for i, argv in enumerate(f.fake.gh.calls) if argv[1:3] == ["pr", "merge"]]
    assert len(merges) == MERGE_ATTEMPTS
    for before, after in zip(merges, merges[1:]):
        assert any(argv[1:3] == ["pr", "view"] for argv in f.fake.gh.calls[before + 1 : after])
    assert f.fake.gh.calls[-1][1:3] == ["pr", "view"], "spent, it asks once more whether the last one landed"


def test_mergeable_unknown_to_the_end_keeps_its_own_refusal(flaky):
    f = flaky
    f.gh.script[("pr", "view")] = [view_with(f.fake, mergeable="UNKNOWN")] * 20
    status, body = merge(f)
    assert status == 409 and body["code"] == "unknown" and body["exhausted"] is True and body["tries"] == MERGE_ATTEMPTS
    assert body["retried"] == [f"mergeable UNKNOWN ×{MERGE_ATTEMPTS}"] and "retried: mergeable UNKNOWN ×8)" in body["error"]
    assert f.fake.gh.merges() == []


@pytest.mark.parametrize("to_manual", [False, True], ids=["as it was", "toggled to MANUAL-MERGE meanwhile"])
def test_a_merge_that_timed_out_after_github_merged_is_recorded_once(flaky, to_manual):
    f = flaky

    def merged_then_timed_out(argv):
        f.fake.gh(argv)  # GitHub merged it...
        return 1, "gh: TimeoutExpired"  # ...and gh never heard back

    f.gh.script[("pr", "merge")] = [merged_then_timed_out]
    if to_manual:
        f.then.append(lambda: flip(f.service, f.lead, "manual"))
    body = ok(merge(f))
    assert body["tries"] == 2 and body["commit"] == "d" * 40 and len(f.fake.gh.merges()) == 1
    step = f.service.runs.step(f.run_id, "S1")
    assert step["merged"]["head"] == H1 and step["merged"]["by"] == "lead merge"
    assert [e["kind"] for e in f.service.runs.history(f.run_id)].count("merged") == 1
    second = refusal(f.service, f.lead)["code"]
    assert second == ("manual" if to_manual else "merged"), "and a second `lead merge` merges nothing"
    assert len(f.fake.gh.merges()) == 1


@pytest.mark.parametrize("fault", [False, True], ids=["heard", "the plugin fails"])
def test_a_merge_tells_the_worktree_plugin_once_github_took_it(green, monkeypatch, fault):
    service, fake, lead, run_id, _worker, _branch = green
    told: list = []

    def merged(url, repo):
        told.append((url, repo, service.runs.step(run_id, "S1")["merged"]["pr"]))
        if fault:
            raise RuntimeError("boom")

    monkeypatch.setattr(fake.worktree, "pull_request_merged", merged, raising=False)
    assert refusal(service, lead)["code"] == "manual" and told == [], "nothing merged"
    flip(service, lead, "auto")
    assert ok(service.handle("merge", {"step": "S1"}, lead))["pr"] == 7
    step = service.runs.step(run_id, "S1")
    assert told == [(step["merged"]["url"], service.runs.run(run_id).get("repo"), 7)], "once, after it is recorded"


def test_a_merge_that_landed_at_another_head_is_refused(flaky):
    f = flaky
    f.gh.script[("pr", "merge")] = [(1, BAD_GATEWAY)]
    f.then.append(lambda: f.fake.gh.pr.update(state="MERGED", headRefOid=H2))
    status, body = merge(f)
    assert status == 409 and body["code"] == "merged" and H2[:12] in body["error"]
    assert f.service.runs.step(f.run_id, "S1").get("merged") is None


def test_a_merge_gh_cannot_confirm_says_so_and_records_nothing(flaky):
    f = flaky
    f.gh.script[("pr", "merge")] = [(1, BAD_GATEWAY)]
    f.then.append(lambda: f.gh.script.update({("pr", "view"): [(1, BAD_GATEWAY)] * 40}))
    status, body = merge(f)
    assert status == 502 and body["code"] == "merge_unconfirmed" and "never merges twice" in body["error"]
    assert len(f.fake.gh.merges()) == 1 and f.service.runs.step(f.run_id, "S1").get("merged") is None


@pytest.mark.parametrize(
    "meanwhile,code",
    [
        (lambda f: f.fake.gh.pr.update(headRefOid=H2), "not_the_claim"),
        (
            lambda f: f.fake.gh.pr.update(statusCheckRollup=[{"name": "lint", "status": "COMPLETED", "conclusion": "FAILURE"}]),
            "checks_failing",
        ),
        (lambda f: flip(f.service, f.lead, "manual"), "manual"),
        (lambda f: next(r for r in f.fake.rows if r["session"] == f.worker).update(state="busy"), "worker_busy"),
    ],
    ids=["head changed", "checks failing", "toggled to MANUAL-MERGE", "worker busy"],
)
@pytest.mark.parametrize("first", ["unknown", "merge failed"])
def test_every_guard_is_read_again_before_a_retry(flaky, meanwhile, code, first):
    f = flaky
    if first == "unknown":
        f.gh.script[("pr", "view")] = [view_with(f.fake, mergeable="UNKNOWN")]
    else:
        f.gh.script[("pr", "merge")] = [(1, BAD_GATEWAY)]  # GitHub failed, and the PR stayed open
    f.then.append(lambda: meanwhile(f))
    status, body = merge(f)
    assert status == 409 and body["code"] == code and body["tries"] == 2
    said = "mergeable UNKNOWN" if first == "unknown" else "HTTP 502 while merging"
    assert body["retried"] == [said] and body["error"].endswith(f"(after 2 tries over 2s; retried: {said})")
    assert len(f.fake.gh.merges()) == (0 if first == "unknown" else 1), "nothing is sent again"
    assert f.service.runs.step(f.run_id, "S1").get("merged") is None


@pytest.mark.parametrize(
    "said",
    ["Head branch was modified. Review and try the merge again.", "Pull request is not mergeable", "HTTP 401: Bad credentials"],
)
def test_a_permanent_refusal_is_never_retried(flaky, said):
    f = flaky
    f.gh.script[("pr", "merge")] = [(1, said)]
    status, body = merge(f)
    assert status == 502 and body["code"] == "github_refused" and "tries" not in body and "retried" not in body
    assert f.sleeps == [] and len(f.fake.gh.merges()) == 1


def test_a_second_merge_of_the_same_step_waits_for_the_first(flaky):
    """Two real calls on two threads: the first is held in its backoff while the second asks."""
    f = flaky
    f.gh.script[("pr", "view")] = [view_with(f.fake, mergeable="UNKNOWN")]
    waiting, go = threading.Event(), threading.Event()

    def held(seconds):
        waiting.set()
        assert go.wait(10), "the test never let the first merge go on"

    f.service.bridge.sleep = held
    first: list = []
    thread = threading.Thread(target=lambda: first.append(merge(f)))
    thread.start()
    assert waiting.wait(10), "the first merge never reached its backoff"
    status, body = merge(f)
    assert status == 409 and body["code"] == "merging" and "already running" in body["error"]
    assert f.fake.gh.merges() == [], "the second call sent nothing"
    go.set()
    thread.join(10)
    ((status, body),) = first
    assert status == 200 and body["tries"] == 2 and len(f.fake.gh.merges()) == 1
    assert f.service._merging == set(), "and the step is free again"


def test_what_is_transient_and_how_long_it_waits():
    for text in (GRAPHQL, BAD_GATEWAY, "HTTP 503: Service Unavailable", "gh: TimeoutExpired", "read: connection reset by peer"):
        assert transient(text), text
    for text in ("HTTP 401: Bad credentials", "Pull request is not mergeable", "HTTP 422: Validation Failed", "", None):
        assert not transient(text), text
    assert retryable("unknown", "GitHub has not worked out whether PR 7 merges yet")
    assert retryable("gh_error", f"gh could not read the PR: {BAD_GATEWAY}")
    assert not retryable("gh_error", "gh could not read the PR: HTTP 404: Not Found")
    assert not retryable("checks_pending", "checks still running on PR 7: ci-ok")
    waits = [retry_wait(n, MERGE_DEADLINE) for n in range(1, MERGE_ATTEMPTS)]
    assert waits[: len(BACKOFF)] == list(BACKOFF) and sum(waits) <= MERGE_DEADLINE, "the two bounds agree"
    assert retry_wait(MERGE_ATTEMPTS, MERGE_DEADLINE) is None and retry_wait(1, 0) is None
    assert retry_wait(5, 3.0) == 3.0, "never a wait past the deadline"


def test_the_cli_waits_as_long_as_a_merge_may_take(monkeypatch):
    seen = {}

    def post(verb, body=None, *, timeout=lead_cli.TIMEOUT):
        seen.update(verb=verb, timeout=timeout)
        return {
            "step": "S1",
            "pr": 7,
            "method": "merge",
            "next": "`tldrack lead close S1`",
            "tries": 3,
            "retried": ["mergeable UNKNOWN ×2"],
        }

    monkeypatch.setattr(lead_cli, "post", post)
    result = CliRunner().invoke(lead_cli.lead, ["merge", "S1"])
    assert result.exit_code == 0 and "merged (merge, after 3 tries: mergeable UNKNOWN ×2)" in result.output
    assert seen == {"verb": "merge", "timeout": MERGE_CLI_TIMEOUT + lead_cli.REVIEW_CLI_TIMEOUT}
    assert MERGE_CLI_TIMEOUT == MERGE_BUDGET + METHOD_GIT_CALLS * GIT_TIMEOUT + CLI_SLACK
    assert MERGE_BUDGET == MERGE_DEADLINE + 2 * GH_TIMEOUT, "a try begun at the deadline still has room to merge and record"


# ── the review's cases: a stale read, the lead's key, trouble that is not GitHub's ──


def test_already_merged_after_a_stale_open_read_is_the_merge_that_landed(flaky):
    f = flaky

    def merged_then_timed_out(argv):
        f.fake.gh(argv)
        return 1, "gh: TimeoutExpired"

    stale = view_with(f.fake, state="OPEN")  # GitHub's read lags its own merge
    f.gh.script[("pr", "merge")] = [merged_then_timed_out, (1, "GraphQL: Pull request is already merged (mergePullRequest)")]
    f.gh.script[("pr", "view")] = [stale, stale]
    body = ok(merge(f))
    assert body["tries"] == 2 and body["retried"] == ["gh timeout while merging"]
    step = f.service.runs.step(f.run_id, "S1")
    assert step["merged"]["head"] == H1 and [e["kind"] for e in f.service.runs.history(f.run_id)].count("merged") == 1


@pytest.mark.parametrize("lost", ["key", "run"], ids=["REKEY during the wait", "run adopted by another lead during the wait"])
def test_a_lead_that_lost_its_key_or_its_run_during_the_wait_merges_nothing(flaky, lost):
    f = flaky
    f.gh.script[("pr", "view")] = [view_with(f.fake, mergeable="UNKNOWN")]
    identity = f.service.runs.run(f.run_id)["lead_identity"]
    if lost == "key":
        f.then.append(lambda: f.service.keys.revoke(identity, "operator REKEY"))
    else:

        def adopted():  # a run with an open step cannot end; it changes lead when another lead adopts it
            f.fake.drop(f.lead)
            ok(f.service.handle("adopt", {"run": f.run_id}, launch(f.service)))

        f.then.append(adopted)
    status, body = merge(f)
    assert status == 403 and body["code"] == NO_KEY, "the CLI rebinds on no_key and asks again"
    assert "nothing more is merged" in body["error"]
    assert body["retried"] == ["mergeable UNKNOWN"] and f.fake.gh.merges() == []


def test_a_merge_that_landed_before_the_lead_lost_its_key_is_still_recorded(flaky):
    f = flaky

    def merged_then_502(argv):
        f.fake.gh(argv)
        return 1, BAD_GATEWAY

    f.gh.script[("pr", "merge")] = [merged_then_502]
    identity = f.service.runs.run(f.run_id)["lead_identity"]
    f.then.append(lambda: f.service.keys.revoke(identity, "operator REKEY"))
    body = ok(merge(f))
    assert body["tries"] == 2 and len(f.fake.gh.merges()) == 1
    assert f.service.runs.step(f.run_id, "S1")["merged"]["head"] == H1, "GitHub's merge is recorded, key or not"


def test_a_worktree_plugin_hiccup_is_retried_not_read_as_no_pr(flaky):
    f = flaky
    real, misses = f.fake.worktree.handle_get, [1]

    def handle_get(path, query):
        if path == "/groups" and misses:
            misses.pop()
            return 503, {"error": "busy"}
        return real(path, query)

    f.fake.worktree.handle_get = handle_get
    body = ok(merge(f))
    assert body["tries"] == 2 and body["retried"] == ["worktree plugin did not list the task group"]


def squash_git(fake, broken):
    """git whose merge commits are one-parent (squash), failing rev-list and the fetch while `broken`."""

    def git(argv):
        if "rev-list" in argv or "fetch" in argv:
            fake.git.calls.append(list(argv))
            if broken:
                return 1, "fatal: unable to access origin"
            if "rev-list" in argv:
                return 0, "\n".join(f"{oid} {'1' * 40}" for oid in argv[argv.index("--parents") + 1 :])
            return 0, ""
        return fake.git(argv)

    return git


def test_a_failed_fetch_while_working_out_the_method_is_retried(flaky):
    f = flaky
    f.fake.gh.history = ["e" * 40]
    broken = [True]
    f.service.bridge.git = lambda argv: squash_git(f.fake, broken[0])(argv)
    f.then.append(lambda: broken.clear() or broken.append(False))
    body = ok(merge(f))
    assert body["method"] == "squash" and body["tries"] == 2
    assert body["retried"][0].endswith("while working out the method")
    assert any("fetch" in argv for argv in f.fake.git.calls)


@pytest.mark.parametrize("said", ["HTTP 502: Bad Gateway", "HTTP 404: Not Found"], ids=["transient", "permanent"])
def test_the_method_is_never_chosen_from_a_failed_history_read(flaky, said):
    f = flaky
    f.fake.gh.history = ["e" * 40]
    f.service.bridge.git = squash_git(f.fake, False)
    f.fake.gh.list_error = said
    f.then.append(lambda: setattr(f.fake.gh, "list_error", None))
    status, body = merge(f)
    if said.startswith("HTTP 404"):
        assert status == 409 and body["code"] == "no_method" and "merged pull requests" in body["error"]
        assert f.fake.gh.merges() == [], "no fallback to the first allowed method"
        return
    assert status == 200 and body["method"] == "squash", "the habit, read once gh could list it: never --merge"
    assert body["retried"] == ["HTTP 502 while working out the method"]


def test_a_transient_history_read_where_checks_never_started_is_retried(flaky):
    f = flaky
    f.fake.gh.open_pr(f.branch, checks=[])
    f.fake.gh.history, f.fake.gh.history_checks = ["e" * 40], False
    f.fake.gh.list_error = "HTTP 503: Service Unavailable"
    f.then.append(lambda: setattr(f.fake.gh, "list_error", None))
    body = ok(merge(f))
    assert body["tries"] == 2 and body["retried"] == ["HTTP 503 while reading the PR"] and len(f.fake.gh.merges()) == 1


def test_an_exhausted_answer_names_everything_it_waited_out(flaky):
    f = flaky
    unknown = view_with(f.fake, mergeable="UNKNOWN")
    f.gh.script[("pr", "view")] = [unknown] * 5 + [(1, BAD_GATEWAY)] * 2 + [unknown]
    status, body = merge(f)
    assert status == 409 and body["code"] == "unknown" and body["exhausted"] is True
    assert body["retried"] == ["mergeable UNKNOWN ×6", "HTTP 502 while reading the PR ×2"]
    assert "retried: mergeable UNKNOWN ×6, HTTP 502 while reading the PR ×2)" in body["error"]


# ── one end for the whole command (lead/merge.py § THE WHOLE COMMAND HAS ONE END) ──


class SlowGh:
    """Every gh call takes `cost` seconds of the service's clock; `starts` is when each began."""

    def __init__(self, gh, clock, cost: float) -> None:
        self.gh, self.clock, self.cost = gh, clock, cost
        self.starts: list[float] = []

    def __call__(self, argv):
        self.starts.append(self.clock.now)
        self.clock.now += self.cost
        return self.gh(argv)


@pytest.mark.parametrize("cost", [1.0, 20.0, 45.0, float(GH_TIMEOUT)])
@pytest.mark.parametrize("unknown", [0, 3, 20], ids=["mergeable", "UNKNOWN 3 times", "UNKNOWN throughout"])
def test_no_gh_call_ends_past_the_end_and_a_merge_sent_is_recorded(flaky, cost, unknown):
    f = flaky
    started = f.service._clock()
    f.gh.script[("pr", "view")] = [view_with(f.fake, mergeable="UNKNOWN")] * unknown
    slow = SlowGh(f.gh, f.service._clock, cost)
    f.service.bridge.gh = slow
    status, body = merge(f)
    end = started + MERGE_BUDGET
    assert slow.starts and all(at + GH_TIMEOUT <= end for at in slow.starts), "no call could end past the end"
    assert f.service._clock() <= end, "the bridge's answer comes by the end"
    recorded = f.service.runs.step(f.run_id, "S1").get("merged")
    assert len(f.fake.gh.merges()) == (1 if recorded else 0), "a merge sent is a merge recorded"
    assert (status == 200) == bool(recorded), body
    if status != 200:
        assert body["code"] in ("out_of_time", "unknown", "gh_error"), body
    assert f.service._gh_end.at is None, "the end is this command's: the thread's next gh call is not held to it"


def test_a_merge_is_never_sent_without_time_to_record_it(flaky):
    f = flaky

    def slow_mergeable(argv):  # GitHub works it out, but the answer takes 130 s
        f.service._clock.now += 130
        f.fake.gh.calls.append(list(argv))
        return 0, json.dumps(f.fake.gh.pr)

    f.gh.script[("pr", "view")] = [view_with(f.fake, mergeable="UNKNOWN"), slow_mergeable]
    status, body = merge(f)
    assert (
        status == 503
        and body["code"] == "out_of_time"
        and "Nothing merged: run `tldrack lead merge S1` again now" in body["error"]
    )
    assert body["retried"] == ["mergeable UNKNOWN"] and "retried: mergeable UNKNOWN)" in body["error"]
    assert f.fake.gh.merges() == [] and f.service.runs.step(f.run_id, "S1").get("merged") is None


def test_a_gh_call_that_could_end_past_the_end_is_not_made(flaky):
    f = flaky
    f.service._gh_end.at = f.service._clock() + GH_TIMEOUT - 1
    assert f.service._gh(["gh", "pr", "view", "7"]) == (1, GH_NO_TIME) and f.fake.gh.calls == []
    f.service._gh_end.at = None
    assert f.service._gh(["gh", "pr", "view", "7", "--json", "number"])[0] == 0, "outside a merge, gh as always"
    assert not transient(GH_NO_TIME), "out of time stops the command: it is no passing failure"
    assert gh_fits(0, GH_TIMEOUT) and not gh_fits(1, GH_TIMEOUT)
    assert merge_fits(0, 2 * GH_TIMEOUT) and not merge_fits(1, 2 * GH_TIMEOUT)


def test_a_history_read_skipped_for_time_is_never_cached(flaky):
    f = flaky
    good = [{"mergeCommit": {"oid": "e" * 40}, "statusCheckRollup": [{"name": "ci-ok"}]}]
    f.service._history._kept[("o/r", "main")] = (f.service._clock(), good)
    f.service._gh_end.at = f.service._clock() + GH_TIMEOUT - 1  # a merge with too little time left
    assert f.service._history.listed("o/r", "main", max_age=0) is None
    f.service._gh_end.at = None
    assert f.service._history._kept[("o/r", "main")][1] == good, "status, NEXT and the watcher keep the read they had"
    assert f.service._repo_checks("https://github.com/o/r/pull/7", "main", max_age=600) is True
    assert not any(argv[1:3] == ["pr", "list"] for argv in f.fake.gh.calls), "no call was made, none is cached"


def test_a_read_skipped_for_time_answers_out_of_time_and_says_run_it_again(flaky):
    f = flaky
    f.gh.script[("pr", "view")] = [view_with(f.fake, mergeable="UNKNOWN")]
    started = f.service._clock()
    # The wait ends with too little time left for the next read of the PR.
    f.then.append(lambda: setattr(f.service._clock, "now", started + MERGE_BUDGET - GH_TIMEOUT + 1))
    status, body = merge(f)
    assert status == 503 and body["code"] == "out_of_time", body
    assert (
        "no time left to read the PR" in body["error"]
        and "Nothing merged: run `tldrack lead merge S1` again now" in body["error"]
    )
    assert body["retried"] == ["mergeable UNKNOWN"] and f.fake.gh.merges() == []


# ── a merge GitHub took is recorded ──────────────────────────────────────────


def unreadable_commit(f, said):
    """gh with the read of the merge commit failing with `said`, and every other call as the script says."""

    def gh(argv):
        if argv[-1] == "state,mergeCommit":
            f.fake.gh.calls.append(list(argv))
            return 1, said
        return f.gh(argv)

    f.service.bridge.gh = gh


def test_a_merge_whose_commit_gh_cannot_read_is_recorded_without_it(flaky):
    f = flaky
    unreadable_commit(f, BAD_GATEWAY)
    body = ok(merge(f))
    assert body["commit"] is None and "tries" not in body and len(f.fake.gh.merges()) == 1
    step = f.service.runs.step(f.run_id, "S1")
    assert step["merged"]["head"] == H1 and step["merged"]["commit"] is None


def test_a_landed_merge_whose_commit_gh_cannot_read_is_recorded_without_it(flaky):
    f = flaky
    real = f.fake.gh

    def merged_then_timed_out(argv):
        real(argv)
        return 1, "gh: TimeoutExpired"

    f.gh.script[("pr", "merge")] = [merged_then_timed_out]
    unreadable_commit(f, GRAPHQL)
    body = ok(merge(f))
    assert body["commit"] is None and body["tries"] == 2 and len(real.merges()) == 1
    assert f.service.runs.step(f.run_id, "S1")["merged"]["commit"] is None


def test_not_merged_only_when_github_names_another_state(flaky):
    f = flaky
    f.gh.script[("pr", "merge")] = [(0, "")]  # gh says done; GitHub queued it, the PR stays OPEN
    status, body = merge(f)
    assert status == 502 and body["code"] == "not_merged" and "says OPEN" in body["error"]
    assert f.service.runs.step(f.run_id, "S1").get("merged") is None


# ── over HTTP: the pane page's two calls ─────────────────────────────────────


@pytest.fixture
def port(tmp_path, monkeypatch):
    monkeypatch.setattr(main_module, "list_tmux_sessions", dict)
    (tmp_path / ".claude-a").mkdir()
    registry = ProfileRegistry(
        [Profile("claude-a", "A", "claude", str(tmp_path / ".claude-a"), True)],
        "claude-a",
        home=tmp_path,
        source="file",
        which=lambda name: f"/usr/bin/{name}",
    )
    handler = build_status_handler(
        profiles=registry,
        rack_db=RackDb(tmp_path / "rack.sqlite"),
        decision_secret=DecisionSecret(SECRET),
        store=StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1, "started_at": 0},
        control=ShutdownControl("status-only"),
        settings=DEV_SETTINGS,
    )
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def call(port, method, path, body=None, headers=None):
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers or {})
    response = conn.getresponse()
    answer = json.loads(response.read())
    conn.close()
    return response.status, answer


SECRET = "the-operators-secret"
PAGE = {"Origin": "http://localhost:5173"}


def test_the_pane_reads_and_flips_through_the_lead_routes(port):
    assert call(port, "GET", "/lead/state?session=vc-3") == (200, {"session": "vc-3", "lead": False})
    assert call(port, "GET", "/lead/state?session=a%20b")[0] == 400
    assert "runs" in call(port, "GET", "/lead/state")[1], "without ?session= it is every run, as before"
    flip = {"lead": "vc-3", "merge": "auto"}
    status, body = call(port, "POST", "/lead/merge-mode", flip, {**PAGE, "X-VC-Decision-Secret": SECRET})
    assert status == 404 and "not a live LEAD" in body["error"], "past the wall, the service's own checks run"


@pytest.mark.parametrize(
    "headers",
    [
        {},  # a lead's own shell: curl with no Origin, no pane header, no secret
        {"X-VC-Decision-Secret": SECRET},  # the secret, but not from a browser page
        PAGE,  # a page, without the secret
        {**PAGE, "X-VC-Decision-Secret": "guessed"},
        {"Origin": "https://evil.example", "X-VC-Decision-Secret": SECRET},
    ],
)
@pytest.mark.parametrize(
    ("path", "body"),
    [("/lead/merge-mode", {"lead": "vc-3", "merge": "auto"}), ("/lead/ceiling", {"lead": "vc-3", "parallel": 8})],
)
def test_only_the_operators_page_with_the_decision_secret_flips_a_setting(port, headers, path, body):
    status, answer = call(port, "POST", path, body, headers)
    assert status == 403, answer


def test_the_ceiling_passes_the_wall_like_the_merge_setting(port):
    status, body = call(port, "POST", "/lead/ceiling", {"lead": "vc-3", "parallel": 4}, {**PAGE, "X-VC-Decision-Secret": SECRET})
    assert status == 404 and "not a live LEAD" in body["error"], "past the wall, the service's own checks run"


def test_the_work_persona_route_is_gone(port):
    assert call(port, "GET", "/persona?session=vc-3")[0] == 404


def test_the_browser_may_send_the_secret_to_the_merge_setting_and_to_no_other_lead_verb(port):
    def allowed(path):
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("OPTIONS", path, headers=PAGE)
        response = conn.getresponse()
        response.read()
        conn.close()
        return response.status, response.getheader("Access-Control-Allow-Headers") or ""

    for path in ("/lead/merge-mode", "/lead/ceiling"):
        status, headers = allowed(path)
        assert status == 204 and "X-VC-Decision-Secret" in headers, path
    assert "X-VC-Decision-Secret" not in allowed("/lead/merge")[1]
