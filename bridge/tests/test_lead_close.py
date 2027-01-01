"""The verified close (lead/close.py): the truth table, then the route doing it for real."""

import hashlib
from dataclasses import replace
from pathlib import Path

import pytest
import json
from click.testing import CliRunner

from lead_fakes import H1, H2, build, worker_appears, launch_and_start, ok, publish

from tldrack.lead.close import (
    BY_HAND,
    CloseFacts,
    Dirty,
    decide_close,
    dirty_paths,
    dirty_text,
    merge_proof,
    read_pr,
    read_status,
    tree_clean,
    verify_merge,
)
from tldrack.lead import cli as lead_cli
from tldrack.lead import runs as runs_module
from tldrack.lead.brief import _event_phrase
from tldrack.lead.plan_link import proof_of
from tldrack.lead.runs import LeadError, next_actions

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
    stale = decide_close(replace(report, report_ok=False, report_stale=True))
    assert stale[0] == "stale_report" and "lead report <file>` again" in stale[1], "a changed copy is not a report never saved"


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


def escalate(service, lead, **fields):
    return ok(service.handle("escalate", {"title": "Main is red: fix it here?", "detail": "", "steps": ["S1"], **fields}, lead))[
        "key"
    ]


def test_a_decision_with_an_assumption_does_not_hold_the_close_and_its_answer_still_reopens(published):
    service, fake, lead, run_id, worker, _ = published
    key = escalate(service, lead, blocking=False, assume="leave it to another step")
    assert ok(service.handle("close", {"step": "S1"}, lead))["killed"] is True and fake.killed == [worker]
    assert [row["key"] for row in service.inbox.open_rows(run_id)] == [key], "the operator is still asked"
    assert service.inbox.answer(key, "text", "fix it in this step")["reopened"] == ["S1"]
    assert service.runs.step(run_id, "S1")["state"] == "reopened"


def test_a_blocking_decision_holds_the_close_until_it_is_answered(published):
    service, fake, lead, _, _, _ = published
    key = escalate(service, lead, blocking=True)
    status, body = service.handle("close", {"step": "S1"}, lead)
    assert status == 409 and body["code"] == "open_question" and key in body["error"] and fake.killed == []
    service.inbox.answer(key, "text", "leave it")
    assert ok(service.handle("close", {"step": "S1"}, lead))["killed"] is True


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


def test_a_reopened_step_cannot_prove_a_new_close_with_an_old_merge():
    previous = {"pr": 7, "url": "https://github.com/o/r/pull/7", "head": H1}
    step = {"kind": "change", "state": "closed", "merged": previous, "close_facts": {"claim": H2, "merge": "open"}}
    assert proof_of(step) is None
    later = {"pr": 8, "url": "https://github.com/o/r/pull/8", "head": H2}
    assert proof_of({**step, "merged": later}) == later["url"]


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


# ── a dirty tree, named (lead/close.py § A DIRTY TREE, NAMED) ──────────────

UNTRACKED_GATE = "? reports/gate.md\0"


def entry(path: str, xy: str = ".M") -> str:
    return f"1 {xy} N... 100644 100644 100644 {H1} {H1} {path}\0"


class StatusGit:
    """A git that answers `status --porcelain=v2 -z` with `out`, or fails with `code`; `calls` is every argv."""

    def __init__(self, out: str = "", code: int = 0) -> None:
        self.out, self.code, self.calls = out, code, []

    def __call__(self, argv):
        self.calls.append(argv)
        return self.code, self.out


def test_status_probes_do_not_lock_the_index_when_a_timeout_can_kill_git(tmp_path):
    git = StatusGit()
    assert tree_clean(tmp_path, git)
    assert dirty_paths(tmp_path, git) == Dirty((), 0, 0)
    assert len(git.calls) == 2
    assert all(argv[3:5] == ["--no-optional-locks", "status"] for argv in git.calls)


def test_dirty_paths_lists_untracked_files_and_says_git_failure_apart_from_clean(tmp_path):
    git = StatusGit(UNTRACKED_GATE)
    assert dirty_paths(tmp_path, git) == Dirty(("reports/gate.md",), untracked=1, changed=0)
    assert "--untracked-files=all" in git.calls[0], "a new folder's file is named, not the folder"
    assert dirty_paths(tmp_path, StatusGit("")) == Dirty((), 0, 0)
    assert dirty_paths(tmp_path, StatusGit(code=128)) is None
    assert dirty_paths(tmp_path / "gone", git) is None and dirty_paths(None, git) is None


def test_read_status_reads_each_kind_a_rename_once_and_a_path_with_spaces_whole():
    out = (
        entry("a b.py")
        + f"2 R. N... 100644 100644 100644 {H1} {H1} R100 new.py\0old.py\0"
        + f"u UU N... 100644 100644 100644 100644 {H1} {H1} {H1} c.py\0"
        + UNTRACKED_GATE
    )
    assert read_status(out, limit=10) == Dirty(("a b.py", "new.py", "c.py", "reports/gate.md"), untracked=1, changed=3)


def test_the_text_names_at_most_limit_paths_and_the_total():
    out = "".join(entry(f"f{i}.py") for i in range(4)) + "? n1.md\0? n2.md\0"
    held = read_status(out, limit=2)
    assert held.paths == ("f0.py", "f1.py") and held.total == 6
    assert dirty_text(held) == "4 changed, 2 untracked (f0.py, f1.py and 4 more)"
    assert dirty_text(read_status(UNTRACKED_GATE)) == "1 untracked (reports/gate.md)"


def test_the_dirty_refusal_carries_the_paths():
    code, why = decide_close(replace(PASSING, tree_clean=False, dirty="1 untracked (reports/gate.md)"))
    assert code == "dirty" and why == "the worktree has uncommitted changes: 1 untracked (reports/gate.md)"
    assert decide_close(replace(PASSING, tree_clean=False))[1] == "the worktree has uncommitted changes"


RUN = {"parallel_max": 3, "spawn_cap": 9, "spawns": 1}


def a_step(sid: str, state: str, kind: str = "change") -> dict:
    return {"step_id": sid, "state": state, "kind": kind, "after": [], "branch": f"lead/{sid}", "worker_lineage": WORKER_ID}


def test_next_reads_tell_in_place_of_a_close_the_dirty_tree_would_refuse():
    steps = [a_step("S1", "reported", "report"), a_step("S2", "published")]
    workers = {"lead/S2": {"pr_state": "merged"}}
    live = {"S1": {"state": "free"}, "S2": None}
    plain = next_actions(RUN, steps, live=live, workers=workers, parked=set(), questions=[])
    assert [(a["verb"], a["step"]) for a in plain] == [("close", "S1"), ("close", "S2")]
    dirty = {"S1": "1 untracked (reports/gate.md)", "S2": "1 changed (x.py)"}
    named = next_actions(RUN, steps, live=live, workers=workers, parked=set(), questions=[], dirty=dirty)
    assert named == [
        {"verb": "tell", "step": "S1", "why": "close would be refused: 1 untracked (reports/gate.md)"},
        {"verb": "spawn --follow-up", "step": "S2", "why": "close would be refused: 1 changed (x.py)"},
    ], "a gone worker cannot be told: it is followed up"


def reported(tmp_path):
    """A run whose report step S1 saved its report, with its worker live and free."""
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=())
    ok(service.handle("step", {"id": "S1", "title": "Read the gate", "brief": "b", "kind": "report"}, lead))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker_appears(service, fake, lead, "S1", run_id)
    service.runs.save_report(run_id, "S1", "what I found", tmp_path / "reports")
    return service, fake, lead


def next_of(service, lead) -> list[tuple[str, str]]:
    return [(a["verb"], a["why"]) for a in ok(service.handle("status", {}, lead))["next"] if a["step"] == "S1"]


def test_status_names_the_file_a_reported_worker_left_and_shows_no_close(tmp_path):
    service, fake, lead = reported(tmp_path)
    assert next_of(service, lead) == [("close", "report saved")]
    fake.git.clean, fake.git.status_v2 = False, UNTRACKED_GATE
    assert next_of(service, lead) == [("tell", "close would be refused: 1 untracked (reports/gate.md)")]
    text = ok(service.handle("status", {}, lead))["text"]
    assert "reports/gate.md" in text and "close S1" not in text
    status, body = service.handle("close", {"step": "S1"}, lead)
    assert status == 409 and body["code"] == "dirty" and "reports/gate.md" in body["error"]


def test_a_git_error_keeps_close_and_the_close_reports_it(tmp_path):
    service, fake, lead = reported(tmp_path)
    fake.git.clean, fake.git.fail_status = False, True
    assert next_of(service, lead) == [("close", "report saved")]
    assert service.handle("close", {"step": "S1"}, lead)[1]["code"] == "git_error"


def test_the_watchers_tick_never_reads_the_tree(tmp_path):
    service, fake, lead = reported(tmp_path)
    fake.git.calls.clear()
    service.tick()
    assert not any("--porcelain=v2" in argv for argv in fake.git.calls)


# ── a saved report's own copy (lead/close.py § A SAVED REPORT'S OWN COPY) ──

REPORT = "what I found"  # the text `reported` saves


def left_behind(fake, files: dict[str, str]) -> None:
    """The report worker's tree holds these untracked files, and git lists them."""
    (tree,) = [Path(t["path"]) for t in fake.worktree.trees.values()]
    for rel, text in files.items():
        (tree / rel).parent.mkdir(parents=True, exist_ok=True)
        (tree / rel).write_text(text, encoding="utf-8")
    fake.git.clean, fake.git.status_v2 = False, "".join(f"? {rel}\0" for rel in files)


def test_a_report_step_whose_only_untracked_file_is_its_saved_report_closes(tmp_path):
    service, fake, lead = reported(tmp_path)
    left_behind(fake, {"notes/report.md": REPORT})
    assert next_of(service, lead) == [("close", "report saved")], "NEXT reads the same facts as the close"
    body = ok(service.handle("close", {"step": "S1"}, lead))
    assert body["delivered"] == "report"


def test_the_copy_with_one_byte_changed_is_dirty_and_named(tmp_path):
    service, fake, lead = reported(tmp_path)
    left_behind(fake, {"notes/report.md": REPORT + "!"})
    assert next_of(service, lead) == [("tell", "close would be refused: 1 untracked (notes/report.md)")]
    status, body = service.handle("close", {"step": "S1"}, lead)
    assert status == 409 and body["code"] == "dirty" and "notes/report.md" in body["error"]


def test_a_second_stray_file_is_dirty_and_only_it_is_named(tmp_path):
    service, fake, lead = reported(tmp_path)
    left_behind(fake, {"notes/report.md": REPORT, "scratch.txt": "x"})
    status, body = service.handle("close", {"step": "S1"}, lead)
    assert status == 409 and body["code"] == "dirty"
    assert body["error"].endswith("1 untracked (scratch.txt)"), body["error"]


def test_a_change_step_gets_no_exemption(tmp_path):
    service, fake, lead = reported(tmp_path)
    left_behind(fake, {"notes/report.md": REPORT})
    (tree,) = [Path(t["path"]) for t in fake.worktree.trees.values()]
    digest = hashlib.sha256(REPORT.encode()).hexdigest()
    as_change = {"kind": "change", "report_sha256": digest}
    assert service._dirt(as_change, tree) == Dirty(("notes/report.md",), untracked=1, changed=0)
    assert service._dirt({"kind": "report", "report_sha256": digest}, tree) == Dirty((), 0, 0, copies=1)


def test_only_a_plain_file_with_the_saved_bytes_is_a_copy(tmp_path):
    digest = hashlib.sha256(b"r").hexdigest()
    (tmp_path / "copy.md").write_bytes(b"r")
    (tmp_path / "link.md").symlink_to(tmp_path / "copy.md")
    (tmp_path / "dir").mkdir()
    git = StatusGit("? copy.md\0? link.md\0? dir\0? gone.md\0" + entry("copy.md"))
    held = dirty_paths(tmp_path, git, limit=10, report_sha256=digest)
    assert held == Dirty(("link.md", "dir", "gone.md", "copy.md"), untracked=3, changed=1, copies=1)
    assert dirty_paths(tmp_path, git, limit=10).copies == 0, "no saved report, nothing to compare"


def test_lead_report_dash_reads_the_report_from_stdin(monkeypatch):
    sent = []
    monkeypatch.setattr(lead_cli, "post", lambda verb, body: sent.append((verb, body)) or {"ok": True, "report": "S1.md"})
    result = CliRunner().invoke(lead_cli.lead, ["report", "-"], input="piped findings\n")
    assert result.exit_code == 0, result.output
    assert sent == [("report", {"text": "piped findings\n"})]


# ── a saved report: the copy and its hash move together (lead/runs.py § A SAVED REPORT) ──


def report_step(tmp_path):
    """A run whose report step S1 has a live, free worker that has saved nothing yet."""
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=())
    ok(service.handle("step", {"id": "S1", "title": "Read the gate", "brief": "b", "kind": "report"}, lead))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    return service, lead, worker, run_id


def saved(service, run_id) -> tuple[str, str, str]:
    """(state, the copy's text, whether the recorded hash is the copy's)."""
    step = service.runs.step(run_id, "S1")
    ok_, stale = service._report_read(step)
    return step["state"], Path(step["report_path"]).read_text(), "matches" if ok_ and not stale else "stale"


def ready_events(service, run_id) -> list[dict]:
    with service.runs.db.read() as conn:
        rows = conn.execute("SELECT detail FROM lead_events WHERE run_id = ? AND kind = 'ready' ORDER BY id", (run_id,))
        return [json.loads(r["detail"]) for r in rows]


def test_a_second_report_revises_the_copy_with_its_hash_and_the_step_still_closes(tmp_path):
    service, lead, worker, run_id = report_step(tmp_path)
    ok(service.handle("report", {"text": "what I found"}, worker))
    assert saved(service, run_id) == ("reported", "what I found", "matches")
    ok(service.handle("report", {"text": "what I found, update 2"}, worker))
    assert saved(service, run_id) == ("reported", "what I found, update 2", "matches")
    first, second = ready_events(service, run_id)
    assert "revised" not in first and second["revised"] is True, "the lead is woken to read the new one"
    assert _event_phrase({"kind": "ready", "step_id": "S1", "detail": second}) == "S1 ready (report, revised)"
    assert _event_phrase({"kind": "ready", "step_id": "S1", "detail": first}) == "S1 ready (report)"
    ok(service.handle("close", {"step": "S1"}, lead))
    assert service.runs.step(run_id, "S1")["state"] == "closed"


def test_the_same_report_again_records_nothing(tmp_path):
    service, _, worker, run_id = report_step(tmp_path)
    ok(service.handle("report", {"text": "what I found"}, worker))
    ok(service.handle("report", {"text": "what I found"}, worker))
    assert len(ready_events(service, run_id)) == 1, "one report never costs two wakes"
    assert saved(service, run_id) == ("reported", "what I found", "matches")


@pytest.mark.parametrize("state", ["pending", "spawning", "ready", "published", "closed", "failed", "abandoned"])
def test_a_refused_report_touches_no_file(tmp_path, state):
    service, _, worker, run_id = report_step(tmp_path)
    ok(service.handle("report", {"text": "what I found"}, worker))
    path = Path(service.runs.step(run_id, "S1")["report_path"])
    service.runs.update_step(run_id, "S1", state=state)
    with pytest.raises(LeadError) as refused:
        service.runs.save_report(run_id, "S1", "update 2", path.parent)
    assert refused.value.status == 409 and str(refused.value) == f"S1 is {state} now"
    assert path.read_text() == "what I found", "the copy the recorded hash describes is still there"
    assert service._report_read(service.runs.step(run_id, "S1")) == (True, False)
    assert [p.name for p in path.parent.iterdir()] == ["S1.md"], "and no temporary file is left beside it"


def test_a_step_that_never_took_a_report_gets_no_file_from_a_refused_one(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=())
    ok(service.handle("step", {"id": "S1", "title": "Read the gate", "brief": "b", "kind": "report"}, lead))
    folder = tmp_path / "reports"
    with pytest.raises(LeadError):
        service.runs.save_report(run_id, "S1", "too early", folder)
    assert not folder.exists()


@pytest.mark.parametrize("again", ["update 2", "what I found"])
def test_a_copy_changed_behind_the_hash_refuses_the_close_by_name_and_a_report_again_heals_it(tmp_path, again):
    """The state the old order left behind: the copy holds update 2, the row still records the first report."""
    service, lead, worker, run_id = report_step(tmp_path)
    ok(service.handle("report", {"text": "what I found"}, worker))
    Path(service.runs.step(run_id, "S1")["report_path"]).write_text("update 2")
    status, body = service.handle("close", {"step": "S1"}, lead)
    assert status == 409 and body["code"] == "stale_report" and "lead report <file>` again" in body["error"]
    ok(service.handle("report", {"text": again}, worker))
    assert saved(service, run_id) == ("reported", again, "matches")
    ok(service.handle("close", {"step": "S1"}, lead))
    assert service.runs.step(run_id, "S1")["state"] == "closed"


def test_a_missing_copy_is_stale_and_a_step_with_no_report_is_not(tmp_path):
    service, _, worker, run_id = report_step(tmp_path)
    assert service._report_read(service.runs.step(run_id, "S1")) == (False, False)
    ok(service.handle("report", {"text": "what I found"}, worker))
    Path(service.runs.step(run_id, "S1")["report_path"]).unlink()
    assert service._report_read(service.runs.step(run_id, "S1")) == (False, True)


def test_a_copy_that_cannot_be_written_rolls_the_row_back_and_the_retry_lands(tmp_path, monkeypatch):
    service, _, worker, run_id = report_step(tmp_path)

    def full_disk(path, data):
        raise OSError("no space left on device")

    with monkeypatch.context() as patched:
        patched.setattr(runs_module, "_replace_file", full_disk)
        with pytest.raises(OSError):
            service.runs.save_report(run_id, "S1", "what I found", tmp_path / "reports")
    step = service.runs.step(run_id, "S1")
    assert (step["state"], step["report_sha256"], ready_events(service, run_id)) == ("working", None, [])
    ok(service.handle("report", {"text": "what I found"}, worker))
    assert saved(service, run_id) == ("reported", "what I found", "matches")


def test_a_failed_swap_leaves_the_old_copy_and_no_temporary_file(tmp_path, monkeypatch):
    path = tmp_path / "reports" / "S1.md"
    runs_module._replace_file(path, b"first")

    def refuse(src, dst):
        raise OSError("cross-device link")

    monkeypatch.setattr(runs_module.os, "replace", refuse)
    with pytest.raises(OSError):
        runs_module._replace_file(path, b"second")
    assert path.read_bytes() == b"first" and [p.name for p in path.parent.iterdir()] == ["S1.md"]
