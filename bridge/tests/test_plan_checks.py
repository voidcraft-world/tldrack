"""Acceptance evidence at real git commits. No test reads a live bridge or a real CI service."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from test_lead_plan import NOW, TODAY, Planned, base, merged, run_step
from test_plan_cli import on_disk, rack as rack, run
from test_plan_page import drawn
from tldrack import plan_checks, plan_doc, plan_page
from tldrack.lead import plan_link
from tldrack.plan_doc import PlanError


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, cwd=root, check=True).stdout.strip()


def commit(root: Path, text: str) -> str:
    (root / "a.txt").write_text(text)
    git(root, "add", "a.txt")
    git(
        root,
        "-c",
        "user.name=Example",
        "-c",
        "user.email=example@invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-m",
        "sample",
    )
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init")
    git(tmp_path, "remote", "add", "origin", "git@github.com:org/repo.git")
    return tmp_path


def checked_plan(path, *, github=False, operator=False):
    plan = base()
    step = plan_doc.step_of(plan, "2.1")
    step["checks"] = [{"kind": "file", "path": "a.txt"}, {"kind": "contains", "path": "a.txt", "text": "ready"}]
    if github:
        step["checks"].append({"kind": "github", "name": "ci-ok"})
    if operator:
        step["gate"] = "operator"
    path.write_text(plan_page.new_page(plan))
    return plan


def test_preview_and_locked_tick_on_the_same_branch_read_different_heads(repo, rack):
    sha = commit(repo, "ready")
    path = repo / "plan.html"
    plan = checked_plan(path)
    args = ("2.1", "-p", path)
    assert "Required checks" in run("brief", *args).output
    assert run("verify", *args).exit_code == 0
    assert json.loads(run("verify", *args, "--json").output)["revision"] == sha
    assert not rack.calls
    before = path.read_bytes()
    next_sha = commit(repo, "pending")
    (repo / "a.txt").write_text("ready")
    assert "literal text missing" in run("done", *args).output
    assert path.read_bytes() == before and not rack.pushes()
    assert run("verify", *args).exit_code == 1
    assert run("verify", *args, "--revision", sha).exit_code == 0
    assert "full commit id" in run("verify", *args, "--revision", "--help").output
    assert "no checks" in run("verify", "1.2", "-p", path).output
    with pytest.raises(PlanError, match="needs verification"):
        plan_doc.mark_done(plan, "2.1", "", TODAY)
    last = commit(repo, "ready now")
    assert run("done", *args).exit_code == 0
    finished = on_disk(path)
    step = plan_doc.step_of(finished, "2.1")
    assert step["done"]["evidence"]["revision"] == last
    assert "different revision" in run("verify", *args, "--revision", next_sha).output
    step["checks"][0]["path"] = "changed"
    assert "stale" in str(plan_doc.validate(finished))
    del step["checks"]
    assert "evidence needs checks" in str(plan_doc.validate(finished))
    assert run("reopen", *args).exit_code == 0
    assert not plan_doc.step_of(on_disk(path), "2.1").get("done")


def test_linked_worktree_checks_its_commit_but_records_it_in_main(repo, rack, monkeypatch):
    commit(repo, "pending")
    path = repo / "plan.html"
    checked_plan(path)
    branch = repo / "worktree"
    git(repo, "worktree", "add", "--detach", str(branch))
    revision = commit(branch, "ready")
    monkeypatch.chdir(branch)
    assert run("done", "2.1", "-p", path).exit_code == 0
    assert plan_doc.step_of(on_disk(path), "2.1")["done"]["evidence"]["revision"] == revision


def action(sha: str) -> dict:
    return {
        "id": 123,
        "name": "ci-ok",
        "app": {"slug": "github-actions"},
        "status": "completed",
        "conclusion": "success",
        "head_sha": sha,
    }


def test_checked_operator_gate_keeps_its_verdict_and_uses_only_the_merged_head(repo, rack, monkeypatch):
    sha = commit(repo, "ready")
    commit(repo, "pending")
    path = repo / "plan.html"
    plan = checked_plan(path, github=True, operator=True)
    assert (
        "awaiting the operator"
        in plan_link.reconcile(plan, [run_step("S1", "2.1", "closed", **merged(3))], now=NOW, today=TODAY)[0]
    )
    assert plan_doc.step_of(plan, "2.1")["state"] == "todo"
    led = rack.answers["/plan/led"]
    led["revision"] = None
    assert "needs one verified" in run("done", "2.1", "yes", "-p", path).output
    led["revision"] = sha
    assert "verdict" in run("done", "2.1", "-p", path).output

    def gh(argv, timeout):
        assert argv == [
            "gh",
            "api",
            "--hostname",
            "github.com",
            f"repos/org/repo/commits/{sha}/check-runs?filter=latest&per_page=100",
        ]
        return 0, json.dumps({"total_count": 1, "check_runs": [action(sha)]})

    monkeypatch.setattr(plan_checks, "run_gh", gh)
    assert run("done", "2.1", "yes", "-p", path).exit_code == 0
    step = plan_doc.step_of(on_disk(path), "2.1")
    assert step["done"]["evidence"] == {"revision": sha, "criteria": plan_doc.criteria_digest(step), "runs": ["123"]}
    out = drawn(repo, path.read_text())
    assert sha in out["text"] and "ci-ok · run 123" in out["text"] and 'contains "ready"' in out["text"]


def test_lead_checks_its_merged_revision_and_never_a_report_or_an_ambiguous_delivery(repo):
    sha = commit(repo, "ready")
    newer = commit(repo, "pending")
    path = repo / "plan.html"
    plan = checked_plan(path)
    step = run_step("S1", "2.1", "closed", **merged(1))
    step["merge_proof"]["head"] = newer
    report = run_step("S2", "2.1", "closed", kind="report")

    def reconcile(*steps):
        return plan_link.reconcile(plan, list(steps), now=NOW, today=TODAY, directory=path.parent)

    assert "checks failed" in reconcile(step)[0]
    assert "one verified" in reconcile(report)[0]
    step["merge_proof"]["head"] = sha
    assert "one verified" in reconcile(step, report)[0]
    assert "one verified" in reconcile(step, run_step("S2", "2.1", "working"))[0]
    assert "not verified" in reconcile({**step, "merge_proof": None})[0]
    assert "done" in reconcile(step)[0]
    assert plan_doc.step_of(plan, "2.1")["done"]["evidence"]["revision"] == sha
    assert reconcile(step) == []


def test_a_note_does_not_waive_a_required_check_for_next_or_spawn(tmp_path):
    planned = Planned(tmp_path)
    plan_doc.step_of(planned.plan, "1.2")["checks"] = [{"kind": "file", "path": "a.txt"}]
    plan_doc.add_note(planned.plan, "2.1", "1.2: start anyway")
    planned.push()
    planned.add()
    holds = plan_link.operator_holds(planned.service.runs.steps(planned.run_id), planned.plan)
    assert "verified completion of 1.2" in holds["S1"]
    assert planned.spawn()[0] == 409
    assert planned.spawn(plan_current=False)[0] == 409


@pytest.mark.parametrize(
    "override",
    [
        {"app": {"slug": "someone-else"}},
        {"head_sha": "wrong"},
        {"status": "pending"},
        {"conclusion": "skipped"},
        {"id": True},
        {"id": -1},
        {"name": "other"},
    ],
)
def test_a_check_must_be_successful_and_from_the_expected_source(override):
    assert not plan_checks._passed_run([{**action("sha"), **override}], "ci-ok", "sha")
    assert not plan_checks._passed_run([action("sha"), action("sha")], "ci-ok", "sha")


@pytest.mark.parametrize("reply", [(1, ""), (0, "{"), (0, '{"total_count": 3, "check_runs": []}')])
def test_unavailable_or_incomplete_results_never_prove_a_step(repo, monkeypatch, reply):
    monkeypatch.setattr(plan_checks, "run_gh", lambda *args, **kw: reply)
    commit(repo, "ready")
    path = repo / "plan.html"
    checked_plan(path, github=True)
    preview = run("verify", "2.1", "-p", path, "--json")
    assert preview.exit_code == 1
    checks = json.loads(preview.output)["results"]
    assert checks[0]["error"] is None and "GitHub" in checks[2]["error"]


def test_a_check_never_reads_a_link_or_an_oversize_file(repo):
    (repo / "link").symlink_to("a.txt")
    git(repo, "add", "link")
    sha = commit(repo, "x" * (plan_checks.MAX_BLOB + 1))
    assert "regular" in plan_checks._file_error(repo, sha, {"kind": "file", "path": "link"})
    assert "MiB" in plan_checks._file_error(repo, sha, {"kind": "contains", "path": "a.txt", "text": "x"})
    git(repo, "remote", "set-url", "origin", "https://example.invalid/org/repo")
    with pytest.raises(PlanError, match="github.com origin"):
        plan_checks._actions(repo, sha)


def test_unavailable_commits_and_moving_heads_are_not_proof(tmp_path, monkeypatch):
    step = {"checks": [{"kind": "file", "path": "example"}]}
    with pytest.raises(PlanError, match="checkout"):
        plan_checks.evaluate(tmp_path, step)
    git(tmp_path, "init")
    with pytest.raises(PlanError, match="failed"):
        plan_checks.evaluate(tmp_path, step)
    with pytest.raises(PlanError, match="verify the commit"):
        plan_checks._git(tmp_path / "missing", "status")
    commit(tmp_path, "ready")
    real = plan_checks._git
    monkeypatch.setattr(plan_checks, "_git", lambda *args: b"invalid")
    with pytest.raises(PlanError, match="confirm"):
        plan_checks.evaluate(tmp_path, step)
    monkeypatch.setattr(plan_checks, "_git", real)
    heads = iter([git(tmp_path, "rev-parse", "HEAD"), "b" * 40])
    monkeypatch.setattr(plan_checks, "_revision", lambda *args: next(heads))
    with pytest.raises(PlanError, match="HEAD moved"):
        plan_checks.evaluate(tmp_path, step)
