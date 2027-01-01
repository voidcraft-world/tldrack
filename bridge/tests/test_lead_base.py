"""A run's base (lead/base.py): it comes from the flag or the plan, and moves until the run's first pull request."""

import subprocess
import threading

import pytest
from lead_fakes import H1, MAIN, build, launch_and_start, ok, publish, worker_appears

from tldrack.lead.base import stray

NEW = "e" * 40
FEATURE = "feat/new-inbox"


def git_with_feature(fake):
    """`origin` holds `main` and FEATURE (at NEW, holding MAIN); any other branch cannot be fetched."""
    original = fake.git

    def git(argv):
        ref = argv[-1].rpartition(":")[2].removeprefix("refs/remotes/origin/")
        if "fetch" in argv and ref not in ("main", FEATURE):
            return 1, "no such ref"
        if argv[3:4] == ["rev-parse"] and ref == FEATURE:
            return 0, NEW
        return original(argv)

    fake.git.ancestry.add((MAIN, NEW))
    return git


def ready_run(tmp_path, steps=("S1", "S2")):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=steps)
    service.bridge.git = git_with_feature(fake)
    return service, fake, lead, run_id


def events(service, run_id) -> list[dict]:
    with service.runs.db.read() as conn:
        return [
            dict(r) for r in conn.execute("SELECT kind, detail FROM lead_events WHERE run_id = ? AND kind = 'base'", (run_id,))
        ]


def test_a_live_worker_is_kept_and_later_workers_branch_from_the_new_base(tmp_path):
    """The night it was needed: S1 has worked and committed, nothing is published, and the run is on the wrong base."""
    service, fake, lead, run_id = ready_run(tmp_path)
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker_appears(service, fake, lead, "S1", run_id)
    said = ok(service.handle("base", {"base": FEATURE}, lead))
    assert (said["from"], said["base"], said["kept"]) == ("main", FEATURE, ["S1"])
    assert f"main → {FEATURE}" in said["text"] and "S1" in said["text"]
    assert fake.killed == [] and fake.worktree.group["base"] == FEATURE
    assert service.runs.run(run_id)["base"] == FEATURE and len(events(service, run_id)) == 1
    ok(service.handle("spawn", {"step": "S2"}, lead))
    assert fake.worktree.creates[-1]["base"] == NEW
    assert f"base main → {FEATURE}" in ok(service.handle("status", {}, lead))["text"]


def test_the_worker_reads_the_base_the_run_has_now(tmp_path):
    service, fake, lead, run_id = ready_run(tmp_path)
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    assert "Base:" not in ok(service.handle("brief", {}, worker))["text"]
    ok(service.handle("base", {"base": FEATURE}, lead))
    assert f"Base: origin/{FEATURE}" in ok(service.handle("brief", {}, worker))["text"]


def test_a_run_with_no_worker_yet_moves_too(tmp_path):
    service, fake, lead, run_id = ready_run(tmp_path)
    ok(service.handle("base", {"base": FEATURE}, lead))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    assert fake.worktree.group["base"] == FEATURE and fake.worktree.creates[-1]["base"] == NEW


def test_the_first_pull_request_fixes_the_base(tmp_path):
    service, fake, lead, run_id = ready_run(tmp_path)
    ok(service.handle("spawn", {"step": "S1"}, lead))
    publish(fake, service.runs.step(run_id, "S1")["branch"])
    status, refused = service.handle("base", {"base": FEATURE}, lead)
    assert status == 409 and "first pull request" in refused["error"] and "pull/7" in refused["error"]
    assert service.runs.run(run_id)["base"] == "main" and events(service, run_id) == []


def test_a_branch_holding_what_the_new_base_lacks_is_refused_until_its_step_is_abandoned(tmp_path):
    service, fake, lead, run_id = ready_run(tmp_path)
    ok(service.handle("spawn", {"step": "S1"}, lead))
    fake.git.ancestry.clear()
    status, refused = service.handle("base", {"base": FEATURE}, lead)
    assert status == 409 and "S1's branch holds" in refused["error"] and MAIN[:10] in refused["error"]
    assert fake.worktree.group["base"] == "main" and service.runs.run(run_id)["base"] == "main"
    service.runs.update_step(run_id, "S1", state="abandoned")
    assert ok(service.handle("base", {"base": FEATURE}, lead))["kept"] == []


def test_an_abandoned_step_is_withdrawn_from_the_group_and_its_siblings_are_not(tmp_path):
    service, fake, lead, run_id = ready_run(tmp_path)
    for step in ("S1", "S2"):
        ok(service.handle("spawn", {"step": step}, lead))
    ok(service.handle("abandon", {"step": "S1", "reason": "its pull request would not open"}, lead))
    group = fake.worktree.group
    assert [w.get("withdrawn", False) for w in group["workers"]] == [True, False]
    assert service.runs.step(run_id, "S1")["state"] == "abandoned"


def test_a_step_stays_until_the_group_knows_that_it_is_abandoned(tmp_path):
    service, fake, lead, run_id = ready_run(tmp_path)
    ok(service.handle("spawn", {"step": "S1"}, lead))
    fake.worktree.withdraw_fault = 500
    status, refused = service.handle("abandon", {"step": "S1", "reason": "r"}, lead)
    assert status == 503 and "could still be published" in refused["error"] and "locked" in refused["error"]
    assert service.runs.step(run_id, "S1")["state"] != "abandoned"
    fake.worktree.withdraw_fault = None
    ok(service.handle("abandon", {"step": "S1", "reason": "r"}, lead))


def test_a_step_the_group_never_had_is_abandoned_all_the_same(tmp_path):
    service, fake, lead, run_id = ready_run(tmp_path)
    ok(service.handle("spawn", {"step": "S1"}, lead))
    fake.worktree.group["workers"].clear()
    ok(service.handle("abandon", {"step": "S1", "reason": "it never joined"}, lead))
    ok(service.handle("abandon", {"step": "S2", "reason": "never started"}, lead))


def test_a_step_is_abandoned_and_its_run_ends_when_the_plugin_no_longer_serves_the_repository(tmp_path):
    service, fake, lead, run_id = ready_run(tmp_path)
    ok(service.handle("spawn", {"step": "S1"}, lead))
    fake.worktree.withdraw_fault = 404
    for step in service.runs.steps(run_id):
        ok(service.handle("abandon", {"step": step["step_id"], "reason": "its repository was removed"}, lead))
    assert ok(service.handle("end", {}, lead))["state"] == "ended"


@pytest.mark.parametrize("name", ["--force", "HEAD", "", None, 7])
def test_a_base_that_is_no_branch_name_is_refused(tmp_path, name):
    service, _fake, lead, _ = ready_run(tmp_path)
    assert service.handle("base", {"base": name}, lead)[0] == 400


@pytest.mark.parametrize("remote", [0, 2, 128])
def test_spawn_names_a_vanished_base_only_when_origin_confirms_it(tmp_path, remote):
    service, fake, lead, run_id = ready_run(tmp_path)
    ok(service.handle("base", {"base": FEATURE}, lead))
    previous = service.bridge.git

    def git(argv):
        if "fetch" in argv:
            return 1, ""
        if "ls-remote" in argv:
            assert argv[3:] == ["ls-remote", "--exit-code", "--heads", "origin", f"refs/heads/{FEATURE}"]
            return remote, ""
        return previous(argv)

    service.bridge.git = git
    status, reply = service.handle("spawn", {"step": "S1"}, lead)
    if remote == 2:
        assert status == 409 and f"origin/{FEATURE} is missing" in reply["error"] and "merge commit" in reply["error"]
    else:
        assert status == 503 and reply["error"] == f"could not fetch origin/{FEATURE}"
    assert service.runs.step(run_id, "S1")["state"] == "pending"


def test_a_base_that_is_not_on_origin_is_refused(tmp_path):
    service, _fake, lead, run_id = ready_run(tmp_path)
    status, refused = service.handle("base", {"base": "feat/typo"}, lead)
    assert status == 409 and "is the branch pushed" in refused["error"] and service.runs.run(run_id)["base"] == "main"


def test_a_move_cut_off_between_the_group_and_the_run_is_completed_by_the_same_command(tmp_path):
    service, fake, lead, run_id = ready_run(tmp_path)
    ok(service.handle("spawn", {"step": "S1"}, lead))
    fake.worktree.group["base"] = FEATURE  # the bridge stopped here
    ok(service.handle("base", {"base": FEATURE}, lead))
    assert service.runs.run(run_id)["base"] == FEATURE
    fake.worktree.group["base"] = "main"
    ok(service.handle("base", {"base": FEATURE}, lead))
    assert fake.worktree.group["base"] == FEATURE and len(events(service, run_id)) == 1, "one move, one event"


def test_a_spawn_and_a_move_never_overlap(tmp_path):
    service, fake, lead, run_id = ready_run(tmp_path)
    ok(service.handle("spawn", {"step": "S1"}, lead))
    inside, go = threading.Event(), threading.Event()
    post = fake.worktree.handle_post

    def slow(path, query, body):
        if path == "/create":
            inside.set()
            assert go.wait(10)
        return post(path, query, body)

    fake.worktree.handle_post = slow
    spawn = threading.Thread(target=lambda: service.handle("spawn", {"step": "S2"}, lead))
    spawn.start()
    try:
        assert inside.wait(10)
        status, refused = service.handle("base", {"base": FEATURE}, lead)
        assert status == 409 and "being spawned" in refused["error"]
    finally:
        go.set()
        spawn.join(10)
    ok(service.handle("base", {"base": FEATURE}, lead))
    with service._base_moving(run_id):
        status, refused = service.handle("spawn", {"step": "S2", "follow_up": True}, lead)
        assert status == 409 and "base is changing" in refused["error"]


def test_only_the_lead_moves_it(tmp_path):
    service, fake, lead, run_id = ready_run(tmp_path)
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    assert service.handle("base", {"base": FEATURE}, worker)[0] == 403


def test_the_start_says_the_base_and_the_cap_it_took(tmp_path):
    service, _fake, _ = build(tmp_path)
    lead = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    said = ok(service.handle("start", {"title": "T", "plan_text": "# p", "base": FEATURE, "parallel": 8}, lead))["text"]
    assert f"Base {FEATURE}, 3 workers at most (asked for 8; the operator's ceiling is 3)." in said


# ── stray, against a real repository ─────────────────────────────────────────


def test_stray_names_what_the_branch_took_from_the_old_base(tmp_path):
    root = str(tmp_path)

    def git(*args):
        who = ["-c", "user.name=t", "-c", "user.email=t@example.test"]
        return subprocess.run(["git", "-C", root, *who, *args], check=True, capture_output=True, text=True).stdout.strip()

    def run(argv):
        done = subprocess.run(argv, capture_output=True, text=True)
        return done.returncode, done.stdout.strip()

    def commit(name):
        git("commit", "--allow-empty", "-m", name)
        return git("rev-parse", "HEAD")

    git("init", "-b", "main")
    first = commit("first")
    git("branch", "feature")
    git("branch", "work")
    git("switch", "work")
    commit("the step's own")
    git("switch", "main")
    second = commit("second")
    git("update-ref", "refs/remotes/origin/main", second)

    def ask(start=first):
        return stray(run, root, branch="work", start=start, old="main", tip=git("rev-parse", "feature"))

    assert ask() is None, "the step's own commits are no stray"
    git("switch", "work")
    git("merge", "--no-edit", "main")
    assert ask() == second, "it merged the old base in after it was cut"
    git("switch", "feature")
    git("merge", "--no-edit", "main")
    assert ask() is None, "and the new base has that now"
    assert ask(start=H1) == H1, "a start nobody can read is not vouched for"
