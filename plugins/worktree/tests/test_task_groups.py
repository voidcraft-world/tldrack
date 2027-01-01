import json
import subprocess
import uuid
from pathlib import Path

import pytest

from worktree.task_groups import (
    TaskGroupConflict,
    TaskGroups,
    batch_due,
    delivered,
    follows_open_pr,
    needs_repair,
    new_group,
    own_work,
    publishable,
    releasable,
)
from worktree import task_group_runner as runner

PARENT = {"parent_id": str(uuid.uuid4()), "parent_name": "parent"}
SHA = "a" * 40


@pytest.mark.parametrize("phase", ["blocked", "complete"])
def test_outcomes_stay_in_rack_state_without_terminal_input(store, monkeypatch, phase):
    group = make(store, 1)
    if phase == "blocked":
        store.report(group["id"], {"branch": "batch/lane-0", "stage": "blocked", "note": "Waiting for scene review"})
    else:
        ready(store, group)
        store.control(group["id"], "seal")
        store.worker_result(group["id"], "batch/lane-0", pr_status="open", pr_url="https://github.com/o/r/pull/12")
    # Also exercise a legacy record that previously queued terminal notification.
    store.change(group["id"], lambda g: g.update(notified=None))
    monkeypatch.setattr(runner.pr, "_run", lambda *a, **k: pytest.fail("status must not touch terminals or start a process"))
    job = runner.GroupRunner(store, list, Path("/unused"), "main", print)
    job.tick()
    job.tick()
    view = store.views()[0]
    assert view["phase"] == phase
    assert view["parent_id"] == PARENT["parent_id"]
    if phase == "blocked":
        assert view["workers"][0]["note"] == "Waiting for scene review"
    else:
        assert view["opened"] == 1 and view["workers"][0]["pr_url"].endswith("/12")


def make(store, count=2, start=SHA):
    return store.create(
        new_group(
            {"label": "Riverfront", "start_sha": start, "workers": [{"branch": f"batch/lane-{i}"} for i in range(count)]}, PARENT
        )
    )


def ready(store, group, index=0, **extra):
    return store.report(
        group["id"],
        {
            "branch": group["workers"][index]["branch"],
            "stage": "ready",
            "head": SHA,
            "validated": True,
            "title": "Fix riverfront",
            "body": "Behavior and validation.",
            **extra,
        },
    )


@pytest.fixture
def store(tmp_path):
    return TaskGroups(tmp_path / "groups.sqlite")


def test_batch_waits_for_seal_every_ready_and_no_blocker(store):
    group = make(store)
    group = ready(store, group)
    assert group["percent"] == 50 and group["ready"] == 1
    assert not releasable(group)
    group = ready(store, group, 1)
    assert group["percent"] == 100 and not releasable(group)
    group = store.control(group["id"], "seal")
    assert releasable(group)
    group = store.report(group["id"], {"branch": group["workers"][1]["branch"], "stage": "blocked", "note": "missing survey"})
    assert group["blockers"] == 1 and not releasable(group)


def indexed_pr(state="merged", **overrides):
    return {
        "state": state,
        "url": "https://github.com/o/r/pull/24",
        "draft": False,
        "head_oid": SHA,
        "base_ref": "main",
        **overrides,
    }


def test_manual_merge_reconciles_reserved_branch_and_preserves_validation_history(store):
    group = make(store, 1)
    store.report(group["id"], {"branch": "batch/lane-0", "stage": "blocked", "note": "Old review wait"})
    branch = f"pr/{group['id'][:8]}/wt-batch-lane-0/clean"
    store.reconcile_prs({branch: indexed_pr()}, "main")
    result = store.views()[0]
    assert (result["percent"], result["opened"], result["blockers"], result["phase"]) == (100, 1, 0, "complete")
    assert result["ready"] == 0  # delivery must not manufacture visual validation
    assert result["workers"][0]["stage"] == "blocked"
    assert result["workers"][0]["pr_state"] == "merged"
    stamp = result["updated_at"]
    store.reconcile_prs({branch: indexed_pr()}, "main")
    store.reconcile_prs({}, "main")  # truncated/offline index cannot erase known delivery
    assert store.views()[0]["updated_at"] == stamp


@pytest.mark.parametrize(
    "row", [indexed_pr("closed"), indexed_pr(draft=True), indexed_pr(base_ref="unrelated"), indexed_pr(head_oid="invalid")]
)
def test_reconciliation_rejects_non_delivery_evidence(store, row):
    make(store, 1)
    store.reconcile_prs({"batch/lane-0": row}, "main")
    assert store.views()[0]["opened"] == 0


def test_reconciliation_refuses_ambiguous_namespace_and_mismatched_ready_head(store):
    group = make(store, 1)
    prefix = f"pr/{group['id'][:8]}/wt-batch-lane-0/"
    store.reconcile_prs({prefix + "one": indexed_pr(), prefix + "two": indexed_pr()}, "main")
    assert store.views()[0]["opened"] == 0
    ready(store, group)
    store.reconcile_prs({"batch/lane-0": indexed_pr(head_oid="b" * 40)}, "main")
    assert store.views()[0]["opened"] == 0


def test_manual_open_pr_counts_without_claiming_completion_and_allows_final_report(store):
    group = make(store, 1)
    store.report(group["id"], {"branch": "batch/lane-0", "stage": "validate"})
    store.reconcile_prs({"batch/lane-0": indexed_pr("open")}, "main")
    result = store.views()[0]
    assert (result["percent"], result["opened"], result["phase"]) == (80, 1, "working")
    result = ready(store, group)
    assert result["phase"] == "complete"
    assert result["workers"][0]["pr_url"].endswith("/24")


def test_explicit_validation_and_publication_branch_required(store):
    group = make(store)
    for extra in ({"validated": False}, {"head": "bad"}, {"title": ""}, {"body": ""}, {"publication_branch": "someone/else"}):
        with pytest.raises(ValueError):
            ready(store, group, **extra)
    assert store.get(group["id"])["workers"][0]["stage"] == "queued"
    clean = f"pr/{group['id'][:8]}/{group['workers'][0]['session']}/clean"
    assert ready(store, group, publication_branch=clean)["ready"] == 1


def test_duplicate_sessions_and_invalid_stage_rejected(store):
    with pytest.raises(ValueError):
        new_group({"label": "x", "start_sha": SHA, "workers": [{"branch": "a/b"}, {"branch": "a-b"}]}, PARENT)
    group = make(store)
    with pytest.raises(ValueError):
        store.report(group["id"], {"branch": "batch/lane-0", "stage": []})


def test_restart_preserves_members_blockers_and_recovers_only_inflight(store):
    group = make(store)
    ready(store, group)
    store.worker_result(group["id"], "batch/lane-0", pr_status="opening")
    store.report(group["id"], {"branch": "batch/lane-1", "stage": "failed", "note": "launch refused"})
    restored = TaskGroups(store.path)
    restored.recover()
    result = restored.list()[0]
    assert result["workers"][0]["pr_status"] == "pending"
    assert result["blockers"] == 1 and len(result["workers"]) == 2
    assert not releasable(result)


def test_pause_and_frozen_publication(store):
    group = make(store, 1)
    ready(store, group)
    store.control(group["id"], "seal")
    assert not releasable(store.control(group["id"], "pause"))
    assert releasable(store.control(group["id"], "resume"))
    store.worker_result(group["id"], "batch/lane-0", pr_status="opening")
    with pytest.raises(ValueError):
        ready(store, group)


def test_no_side_effect_for_partial_or_failed_batch(store, monkeypatch):
    group = make(store)
    ready(store, group)
    store.control(group["id"], "seal")
    monkeypatch.setattr(runner, "checked", lambda *a, **k: pytest.fail("no network before all ready"))
    job = runner.GroupRunner(store, list, Path("/unused"), "main", print)
    job.tick()


def test_all_preflight_before_any_publish_and_retry_is_idempotent(store, monkeypatch):
    group = make(store)
    ready(store, group)
    ready(store, group, 1)
    store.control(group["id"], "seal")
    monkeypatch.setattr(runner, "checked", lambda *a, **k: "")
    events = []

    def preflight(g, w, m, b):
        events.append("check:" + w["branch"])
        if w["branch"].endswith("1"):
            raise ValueError("dirty")

    monkeypatch.setattr(runner, "preflight", preflight)
    monkeypatch.setattr(runner, "publish", lambda *a: pytest.fail("blocked batch must not publish"))
    job = runner.GroupRunner(store, list, Path("/unused"), "main", print)
    job.tick()
    assert store.list()[0]["blockers"] == 1
    monkeypatch.setattr(runner, "preflight", lambda *a: None)

    def publish(g, w, m, b):
        events.append("publish:" + w["branch"])
        return "https://github.com/o/r/pull/" + str(len(events))

    monkeypatch.setattr(runner, "publish", publish)
    store.control(group["id"], "retry")
    job.tick()
    job.tick()
    assert store.list()[0]["opened"] == 2
    assert len([e for e in events if e.startswith("publish:")]) == 2


def git(path, *args):
    return subprocess.check_output(["git", "-C", str(path), *args], text=True, stderr=subprocess.DEVNULL).strip()


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-b", "main")
    git(path, "config", "user.name", "Fixture")
    git(path, "config", "user.email", "fixture@example.test")
    (path / "code").write_text("base\n")
    git(path, "add", ".")
    git(path, "commit", "-m", "base")
    base = git(path, "rev-parse", "HEAD")
    git(path, "update-ref", "refs/remotes/origin/main", base)
    git(path, "switch", "-c", "batch/lane-0")
    (path / "code").write_text("fixed\n")
    git(path, "commit", "-am", "fix")
    return path, base, git(path, "rev-parse", "HEAD")


def test_real_git_pin_dirty_and_snapshot_guards(store, repo):
    path, base, head = repo
    group = make(store, 1, base)
    group = ready(store, group, head=head)
    worker = group["workers"][0]
    managed = [{"branch": "batch/lane-0", "path": str(path)}]
    assert runner.preflight(group, worker, managed, "main") == (path, "batch/lane-0")
    (path / "code").write_text("changed after validation\n")
    with pytest.raises(ValueError, match="uncommitted"):
        runner.preflight(group, worker, managed, "main")
    git(path, "commit", "-am", "later")
    with pytest.raises(ValueError, match="moved"):
        runner.preflight(group, worker, managed, "main")
    worker["head"] = git(path, "rev-parse", "HEAD")
    group["start_sha"] = head
    with pytest.raises(ValueError, match="snapshot"):
        runner.preflight(group, worker, managed, "main")
    clean = f"pr/{group['id'][:8]}/wt-batch-lane-0/clean"
    git(path, "branch", "-m", clean)
    worker["publication_branch"] = clean
    with pytest.raises(ValueError, match="still contains"):
        runner.preflight(group, worker, [{"branch": clean, "path": str(path)}], "main")


def led_group(store, start, *branches):
    body = {"label": "Run", "start_sha": start, "base": "main", "membership": "open", "release": "each"}
    group = store.create(new_group(body, PARENT))
    for branch in branches:
        store.join(group["id"], {"branch": branch, "start_sha": start})
    return store.get(group["id"])


def test_a_moved_base_is_where_the_next_pull_request_opens(store, repo, monkeypatch):
    path, base, head = repo
    git(path, "update-ref", "refs/remotes/origin/feature", base)
    group = led_group(store, base, "batch/lane-0")
    store.report(
        group["id"],
        {"branch": "batch/lane-0", "stage": "ready", "validated": True, "head": head, "title": "T", "body": "B"},
    )
    store.worker_result(group["id"], "batch/lane-0", pr_status="error", error="no changes against origin")
    moved = store.control(group["id"], "base", "feature")
    assert moved["base"] == "feature"
    worker = moved["workers"][0]
    assert publishable(moved, worker), "a failure judged against the old base is tried again"
    opened = []

    def run(command, cwd, timeout, env=None):
        if command[0] == "gh":
            opened.append(command)
            return 0, "[]" if command[2] == "list" else "https://github.com/o/r/pull/1", ""
        if command[1] in ("push", "fetch"):
            return 0, "", ""
        done = subprocess.run(command, cwd=cwd, capture_output=True, text=True)
        return done.returncode, done.stdout.strip(), done.stderr

    monkeypatch.setattr(runner.pr, "_run", run)
    managed = [{"branch": "batch/lane-0", "path": str(path)}]
    runner.GroupRunner(store, lambda: managed, path, "main", print).tick()
    created = next(c for c in opened if c[2] == "create")
    assert created[created.index("--base") + 1] == "feature"
    assert store.get(group["id"])["workers"][0]["pr_url"].endswith("/pull/1")


def failed_publication(store, *branches):
    group = led_group(store, SHA, *branches)
    for branch in branches:
        store.report(
            group["id"], {"branch": branch, "stage": "ready", "validated": True, "head": "b" * 40, "title": "T", "body": "B"}
        )
        store.worker_result(group["id"], branch, pr_status="error", error="no changes against origin")
    return group["id"]


@pytest.mark.parametrize("again", [("base", "feature"), ("retry",)])
def test_a_withdrawn_worker_is_never_published_by_what_tries_a_failure_again(store, again):
    group_id = failed_publication(store, "lead/a", "lead/b")
    store.control(group_id, "withdraw", branch="lead/a")
    store.control(group_id, *again)
    group = store.get(group_id)
    abandoned, kept = group["workers"]
    assert not publishable(group, abandoned) and abandoned["error"] == "no changes against origin"
    assert publishable(group, kept) and kept["error"] is None


def test_a_withdrawn_worker_stays_out_when_a_paused_group_resumes(store):
    group = led_group(store, SHA, "lead/a")
    store.control(group["id"], "pause")
    store.report(
        group["id"], {"branch": "lead/a", "stage": "ready", "validated": True, "head": "b" * 40, "title": "T", "body": "B"}
    )
    store.control(group["id"], "withdraw", branch="lead/a")
    resumed = store.control(group["id"], "resume")
    assert resumed["auto_pr"] and not publishable(resumed, resumed["workers"][0])
    assert store.control(group["id"], "withdraw", branch="lead/a")["workers"] == resumed["workers"], "said twice, it is one"


def test_only_a_member_of_a_group_that_publishes_each_worker_is_withdrawn(store):
    group = led_group(store, SHA, "lead/a")
    with pytest.raises(ValueError, match="not a member"):
        store.control(group["id"], "withdraw", branch="lead/z")
    batch = store.create(new_group({"label": "Batch", "start_sha": SHA, "workers": [{"branch": "batch/a"}]}, PARENT))
    with pytest.raises(TaskGroupConflict, match="together"):
        store.control(batch["id"], "withdraw", branch="batch/a")


@pytest.mark.parametrize(
    "fields",
    [
        {"pr_url": "https://github.com/o/r/pull/1", "pr_state": "open"},
        {"pr_url": "https://github.com/o/r/pull/1", "pr_state": "merged"},
        {"pr_url": "https://github.com/o/r/pull/1"},
        {"pr_status": "opening"},
        {"landing": {"how": "ancestor", "pr": None, "branch": "lead/a", "oid": SHA}},
    ],
)
def test_a_pull_request_or_landed_work_fixes_the_base(store, fields):
    group = led_group(store, SHA, "lead/a", "lead/b")
    store.worker_result(group["id"], "lead/a", **fields)
    with pytest.raises(TaskGroupConflict, match="lead/a"):
        store.control(group["id"], "base", "feature")
    assert store.get(group["id"])["base"] == "main"
    assert store.control(group["id"], "base", "main")["base"] == "main", "the base it has is no move"


def test_a_closed_pull_request_holds_nothing_and_a_bad_name_moves_nothing(store):
    group = led_group(store, SHA, "lead/a")
    store.worker_result(group["id"], "lead/a", pr_url="https://github.com/o/r/pull/1", pr_state="closed")
    for bad in ("HEAD", "-x", " feature", None):
        with pytest.raises(ValueError):
            store.control(group["id"], "base", bad)
    assert store.control(group["id"], "base", "feature")["base"] == "feature"


def test_restarted_publication_queries_exact_pr_without_another_push(store, repo, monkeypatch):
    path, base, head = repo
    group = ready(store, make(store, 1, base), head=head)
    worker = group["workers"][0]
    calls = []
    original = runner.checked

    def checked(command, cwd, timeout=10):
        if command[:2] == ["git", "push"]:
            calls.append(command)
            return ""
        if command[:3] == ["gh", "pr", "list"]:
            return json.dumps(
                [
                    {
                        "url": "https://github.com/o/r/pull/12",
                        "headRefOid": head,
                        "headRefName": worker["branch"],
                        "baseRefName": "main",
                    }
                ]
            )
        if command[0] == "gh":
            pytest.fail("existing PR must not be recreated")
        return original(command, cwd, timeout)

    monkeypatch.setattr(runner, "checked", checked)
    assert runner.publish(group, worker, [{"branch": worker["branch"], "path": str(path)}], "main").endswith("/12")
    assert calls == []


def test_parent_can_enroll_known_publication_branches_but_cannot_register_a_worker_twice(store):
    group = store.create(
        new_group(
            {
                "label": "Existing batch",
                "start_sha": SHA,
                "workers": [{"branch": "batch/lane-0", "publication_branch": "fix/clean-lane"}],
            },
            PARENT,
        )
    )
    assert ready(store, group)["workers"][0]["publication_branch"] == "fix/clean-lane"
    with pytest.raises(ValueError, match="already belongs"):
        make(store, 1)


def test_polling_view_omits_large_pr_body_but_publication_keeps_it(store):
    group = make(store, 1)
    ready(store, group)
    assert "body" not in store.views()[0]["workers"][0]
    assert store.get(group["id"])["workers"][0]["body"]


def test_new_publication_pushes_the_tested_object_and_uses_body_file(store, repo, monkeypatch):
    path, base, head = repo
    group = ready(store, make(store, 1, base), head=head)
    worker = group["workers"][0]
    calls = []
    original = runner.checked

    def checked(command, cwd, timeout=10):
        if command[:2] == ["git", "push"]:
            calls.append(command)
            return ""
        if command[:3] == ["gh", "pr", "list"]:
            return "[]"
        if command[:3] == ["gh", "pr", "create"]:
            assert Path(command[-1]).read_text() == worker["body"]
            return "https://github.com/o/r/pull/13"
        return original(command, cwd, timeout)

    monkeypatch.setattr(runner, "checked", checked)
    assert runner.publish(group, worker, [{"branch": worker["branch"], "path": str(path)}], "main").endswith("/13")
    assert calls[0][-1] == f"{head}:refs/heads/batch/lane-0"


# ── delivered: a branch that landed inside another branch's PR ──────────────
# The rule of 2026-11-14, over invented groups: lanes of one build merged through ONE combined PR read
# `blocked` with no PR of its own, while the harbor said each had landed.

#: The tip the sweep judged: a stamp needs one, and one that is not the worker's `start_sha` (§ Own work).
TIP = "b" * 40
LANDED = {"how": "ancestor", "pr": 41, "oid": TIP}


def each_group(store, count=2):
    return store.create(
        new_group(
            {
                "label": "Build",
                "start_sha": SHA,
                "membership": "open",
                "release": "each",
                "workers": [{"branch": f"batch/lane-{i}"} for i in range(count)],
            },
            PARENT,
        )
    )


def test_a_landed_worker_with_no_pr_is_delivered_not_a_blocker_and_not_publishable(store):
    group = each_group(store)
    store.report(group["id"], {"branch": "batch/lane-0", "stage": "blocked", "note": "waiting on the combined PR"})
    ready(store, group, 1)
    assert store.list()[0]["blockers"] == 1
    store.reconcile_landing({"batch/lane-0": LANDED, "batch/lane-1": {"how": "commits", "pr": None, "oid": TIP}})
    view = store.list()[0]
    lane = view["workers"][0]
    assert lane["landing"] == {**LANDED, "branch": "batch/lane-0"} and lane["error"] is None
    assert delivered(lane) and not lane["pr_url"]
    assert (view["blockers"], view["percent"], view["phase"]) == (0, 100, "complete")
    assert not publishable(view, lane) and not publishable(view, view["workers"][1])
    with pytest.raises(ValueError, match="frozen"):
        ready(store, group)
    assert not store.awaiting_delivery()


def test_resuming_a_paused_group_never_publishes_a_landed_worker(store, monkeypatch):
    group = each_group(store, 1)
    store.control(group["id"], "pause")
    ready(store, group)
    store.reconcile_landing({"batch/lane-0": LANDED})
    store.control(group["id"], "resume")
    monkeypatch.setattr(runner, "checked", lambda *a, **k: pytest.fail("a landed worker is never published"))
    monkeypatch.setattr(runner, "publish", lambda *a, **k: pytest.fail("a landed worker is never published"))
    runner.GroupRunner(store, list, Path("/unused"), "main", print).tick()
    assert store.list()[0]["phase"] == "complete"


def test_a_batch_releases_without_the_landed_worker_and_never_publishes_it(store, monkeypatch):
    group = make(store)
    ready(store, group, 1)
    store.reconcile_landing({"batch/lane-0": LANDED})
    store.control(group["id"], "seal")
    current = store.get(group["id"])
    assert releasable(current), "a delivered worker waits on nothing"
    assert [batch_due(w) for w in current["workers"]] == [False, True]
    monkeypatch.setattr(runner, "checked", lambda *a, **k: "")
    monkeypatch.setattr(runner, "preflight", lambda g, w, m, b: None)
    published = []
    monkeypatch.setattr(runner, "publish", lambda g, w, m, b: published.append(w["branch"]) or "https://github.com/o/r/pull/9")
    runner.GroupRunner(store, list, Path("/unused"), "main", print).tick()
    assert published == ["batch/lane-1"]
    assert store.list()[0]["phase"] == "complete"


def test_the_publication_branch_landing_delivers_the_worker_too(store):
    group = make(store, 1)
    branch = f"pr/{group['id'][:8]}/wt-batch-lane-0/clean"
    ready(store, group, publication_branch=branch)
    store.reconcile_landing({branch: {"how": "commits", "pr": None, "oid": TIP}})
    assert store.list()[0]["workers"][0]["landing"]["branch"] == branch


def test_a_landed_worker_stops_following_its_own_open_pr(store):
    group = each_group(store, 1)
    ready(store, group)
    store.worker_result(group["id"], "batch/lane-0", pr_url="https://github.com/o/r/pull/5", pr_status="open", pr_state="open")
    current = store.get(group["id"])
    assert follows_open_pr(current, current["workers"][0])
    store.reconcile_landing({"batch/lane-0": LANDED})
    current = store.get(group["id"])
    assert not follows_open_pr(current, current["workers"][0])


def test_landing_is_final_and_waits_for_a_publication_in_flight(store):
    group = make(store, 2)
    store.worker_result(group["id"], "batch/lane-1", pr_status="opening")
    store.reconcile_landing({"batch/lane-0": LANDED, "batch/lane-1": LANDED})
    workers = store.list()[0]["workers"]
    assert delivered(workers[0]) and not delivered(workers[1])
    # A tree CLEANUP removed (its branch gone from every later sweep) never undoes it.
    store.reconcile_landing({})
    store.reconcile_landing({"other": LANDED})
    assert delivered(store.list()[0]["workers"][0])
    assert store.awaiting_delivery()


def test_squash_landing_on_remote_group_base_without_a_local_base_branch(repo, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from worktree.plugin import WorktreePlugin

    path, start, _ = repo
    target = "integration/staging"
    branch = "batch/lane-0"
    git(path, "switch", "--detach", start)
    git(path, "merge", "--squash", branch)
    git(path, "commit", "-m", "Combined work")
    git(path, "update-ref", f"refs/remotes/origin/{target}", git(path, "rev-parse", "HEAD"))
    monkeypatch.setenv("TLDRACK_WORKTREE_PATH", str(tmp_path / "prs.json"))
    plugin = WorktreePlugin(SimpleNamespace(start_dir=path, log=lambda _: None))
    monkeypatch.setattr(plugin, "_start_background", lambda fn, _name: fn())
    monkeypatch.setattr(plugin, "_maybe_refresh_prs", lambda _: None)
    group = plugin._groups.create(
        new_group({"label": "Run", "start_sha": start, "base": target, "workers": [{"branch": branch}]}, PARENT)
    )
    for _ in range(3):
        plugin._sync_group_prs()
    lane = git(path, "rev-parse", branch)
    assert plugin._groups.get(group["id"])["workers"][0]["landing"] == {
        "branch": branch,
        "how": "squash",
        "pr": None,
        "oid": lane,
    }
    assert git(path, "rev-parse", "main") == start


# ── A worker's OWN work is what it committed after its `start_sha` ─────────────
# 2026-11-27: five of five workers spawned after a run's first merges were stamped
# `landed` the moment they existed (`task_groups.py` § Own work owns why).


def fresh_worker_plugin(repo, tmp_path, monkeypatch):
    """A worker branch cut from an `origin/main` that the checkout's local `main` is behind: the operator
    merged PR #7 on the host (a merge commit) and has not pulled. The branch holds no commit of its own."""
    import time
    from types import SimpleNamespace

    from worktree.plugin import WorktreePlugin

    path, start, shipped = repo
    git(path, "switch", "--detach", start)
    git(path, "merge", "--no-ff", "-m", "Merge pull request #7", "batch/lane-0")
    merged = git(path, "rev-parse", "HEAD")
    git(path, "update-ref", "refs/remotes/origin/main", merged)
    git(path, "branch", "lead/fresh", merged)
    git(path, "switch", "main")
    assert git(path, "rev-parse", "main") == start, "the local base is behind the worker's start"
    monkeypatch.setenv("TLDRACK_WORKTREE_PATH", str(tmp_path / "prs.json"))
    plugin = WorktreePlugin(SimpleNamespace(start_dir=path, log=lambda _: None))
    monkeypatch.setattr(plugin, "_start_background", lambda fn, _name: fn())
    monkeypatch.setattr(plugin, "_maybe_refresh_prs", lambda _: None)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 60))
    pr = {"number": 7, "state": "merged", "base_ref": "main", "head_oid": shipped, "merged_at": stamp, "url": "https://x/7"}
    monkeypatch.setattr(plugin._pr_index, "snapshot", lambda: (time.time(), {"batch/lane-0": pr}))
    monkeypatch.setattr(plugin._pr_index, "get", {"batch/lane-0": pr}.get)
    group = plugin._groups.create(
        new_group(
            {
                "label": "Run",
                "start_sha": start,
                "membership": "open",
                "release": "each",
                "workers": [{"branch": "lead/fresh", "start_sha": merged}],
            },
            PARENT,
        )
    )
    return plugin, group, path


def sweep(plugin):
    for _ in range(4):
        plugin._cache = None
        plugin._sync_group_prs()


def test_a_fresh_worker_branch_on_a_base_behind_its_start_is_not_landed(repo, tmp_path, monkeypatch):
    plugin, group, path = fresh_worker_plugin(repo, tmp_path, monkeypatch)
    sweep(plugin)
    worker = plugin._groups.get(group["id"])["workers"][0]
    assert not worker.get("landing"), "every commit it holds is a merged PR's, and none is its own"
    # … so its first `ready` is taken, with the commit it made since.
    git(path, "switch", "lead/fresh")
    (path / "code").write_text("the worker's own change\n")
    git(path, "commit", "-am", "own work")
    head = git(path, "rev-parse", "HEAD")
    plugin._groups.report(
        group["id"], {"branch": "lead/fresh", "stage": "ready", "validated": True, "head": head, "title": "t", "body": "b"}
    )
    sweep(plugin)
    assert not plugin._groups.get(group["id"])["workers"][0].get("landing")


def test_a_stamp_needs_a_tip_that_is_not_the_workers_start(store):
    group = each_group(store, 1)
    lane = store.get(group["id"])["workers"][0]
    assert own_work(group, lane, SHA) is False, "the commit it was cut from is nobody's work"
    assert own_work(group, lane, None) is None and own_work(group, lane, "not a sha") is None
    assert own_work(group, lane, TIP) is True
    assert own_work(group, lane, TIP, lambda start, tip: False) is False, "git counted nothing after the start"
    for landing in ({"how": "commits", "pr": None, "oid": SHA}, {"how": "commits", "pr": None}):
        store.reconcile_landing({"batch/lane-0": landing})
        assert not store.list()[0]["workers"][0].get("landing")
    store.reconcile_landing({"batch/lane-0": LANDED}, counted=lambda start, tip: None)
    assert not store.list()[0]["workers"][0].get("landing"), "git could not count: unknown stamps nothing"
    assert ready(store, group)["ready"] == 1


def test_a_ready_with_a_new_tested_head_beats_the_stamp(store):
    group = each_group(store, 1)
    store.reconcile_landing({"batch/lane-0": LANDED})
    with pytest.raises(ValueError, match="frozen"):
        store.report(group["id"], {"branch": "batch/lane-0", "stage": "validate"})
    with pytest.raises(ValueError, match="frozen"):
        ready(store, group, head=TIP)  # the very tip that landed: nothing new to publish
    with pytest.raises(ValueError, match="frozen"):
        ready(store, group, head=SHA)  # its start: no commit at all
    view = ready(store, group, head="c" * 40)
    lane = view["workers"][0]
    assert not lane.get("landing") and lane["landing_overruled"]["oid"] == TIP and lane["landing_overruled"]["by"] == "c" * 40
    assert lane["stage"] == "ready" and publishable(view, lane)


def test_a_merged_pr_stays_final_against_a_later_ready(store):
    group = each_group(store, 1)
    store.reconcile_landing({"batch/lane-0": LANDED})
    store.worker_result(group["id"], "batch/lane-0", pr_state="merged")
    with pytest.raises(ValueError, match="frozen"):
        ready(store, group, head="c" * 40)


def legacy_stamp(store, group, index=0, **extra):
    """A stamp as `reconcile_landing` wrote it before 2026-11-28: no tip."""
    branch = group["workers"][index]["branch"]
    store.worker_result(group["id"], branch, landing={"how": "commits", "pr": None, "branch": branch}, **extra)


def test_repair_removes_a_stamp_no_commit_earned_and_keeps_one_that_was(store):
    group = each_group(store, 4)
    for index in range(4):
        legacy_stamp(store, group, index)
    assert store.awaiting_delivery(), "a stamp still to re-judge keeps the sweep running"
    landings = {
        "batch/lane-1": {"how": "commits", "pr": None, "oid": TIP},
        "batch/lane-2": {"how": "commits", "pr": None, "oid": SHA},
    }
    verdicts = {"batch/lane-0": False, "batch/lane-1": True, "batch/lane-2": True}
    assert store.repair_landing(landings, verdicts, clock=lambda: 7.0) == ["batch/lane-0", "batch/lane-2"]
    unlanded, earned, fresh, gone = store.list()[0]["workers"]
    assert not unlanded.get("landing") and unlanded["landing_repaired"] == {"how": "commits", "pr": None, "at": 7.0}
    assert earned["landing"]["oid"] == TIP
    assert not fresh.get("landing"), "landed by the sweep, but at the commit it was cut from"
    assert gone["landing"]["kept"] == "branch gone", "nothing can say any more: the stamp stays, as before"
    assert not any(needs_repair(w) for w in store.list()[0]["workers"])
    assert store.repair_landing(landings, verdicts) == [], "each stamp is re-judged once"
    assert ready(store, group)["ready"] == 1, "the repaired worker reports like any other"


def test_repair_waits_for_a_verdict_and_for_git(store):
    group = each_group(store, 1)
    legacy_stamp(store, group)
    store.repair_landing({}, {"batch/lane-0": None})
    landing = {"batch/lane-0": {"how": "commits", "pr": None, "oid": TIP}}
    store.repair_landing(landing, {"batch/lane-0": True}, counted=lambda start, tip: None)
    assert needs_repair(store.list()[0]["workers"][0])
    store.repair_landing(landing, {"batch/lane-0": True}, "other-base")
    assert needs_repair(store.list()[0]["workers"][0]), "another base's sweep says nothing about this group"


def test_the_sweep_repairs_the_stamps_of_2026_11_27(repo, tmp_path, monkeypatch):
    plugin, group, path = fresh_worker_plugin(repo, tmp_path, monkeypatch)
    legacy_stamp(plugin._groups, group)
    with pytest.raises(ValueError, match="frozen"):
        plugin._groups.report(group["id"], {"branch": "lead/fresh", "stage": "research"})
    sweep(plugin)
    worker = plugin._groups.get(group["id"])["workers"][0]
    assert not worker.get("landing") and worker["landing_repaired"]["how"] == "commits"
    plugin._groups.report(group["id"], {"branch": "lead/fresh", "stage": "research"})


# ── The same branch, with no group: the rack's CLEAN reads the harbor's verdict alone ──────────────


def harbor_verdict(plugin, branch):
    """`/state`'s verdict for one branch, after the content tier has had its passes."""
    verdict = None
    for fetched_at in range(1, 5):
        plugin._cache = None
        git_half = plugin._git_snapshot()
        verdict = plugin._state_landing(git_half.taken, git_half.refs, float(fetched_at))[branch]
    return verdict


def test_a_branch_cut_from_a_remote_base_the_local_base_is_behind_carries_no_work(repo, tmp_path, monkeypatch):
    from worktree import landing as landing_mod

    plugin, _group, path = fresh_worker_plugin(repo, tmp_path, monkeypatch)
    verdict = harbor_verdict(plugin, "lead/fresh")
    assert verdict["landing"] == {"how": "ancestor", "pr": None}, "it is on the base as origin has it, by no PR of its own"
    assert not landing_mod.work_landed(verdict["landing"]), "CLEAN would kill an agent that has not started"
    # The branch whose PR that merge carried is still proven by its PR.
    shipped = harbor_verdict(plugin, "batch/lane-0")
    assert shipped["landing"]["pr"] == 7 and landing_mod.work_landed(shipped["landing"])
    # One commit of its own and it is no longer on the remote base: an open branch again.
    git(path, "switch", "lead/fresh")
    (path / "code").write_text("the agent's own change\n")
    git(path, "commit", "-am", "own work")
    assert harbor_verdict(plugin, "lead/fresh")["landed"] is False
