"""The automatic cleanup (auto_cleanup.py), on real temporary repositories.

`Farm` makes a repository with worktrees that every rule would let go: landed by a merged pull request, clean, idle for
ten days, used by nobody. Each keep test then breaks exactly ONE fact and names the reason it expects, so a rule that
stopped working fails its own test and no other. Nothing here can reach the machine's own tmux or GitHub: the kills are
recorded, and the pull requests are written into the index.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from worktree import auto_cleanup as auto
from worktree import create as create_mod
from worktree import landing as landing_mod
from worktree import repos
from worktree.plugin import WorktreePlugin
from worktree.repo import repo_spec
from worktree.repos import RepoRouter
from worktree.task_groups import new_group

DAY = 86400.0
OLD = 10 * DAY


class Host:
    """The bridge's side: a switch, and who uses each tree."""

    def __init__(self, start_dir: Path) -> None:
        self.start_dir = str(start_dir)
        self.lines: list[str] = []
        self.on = True
        #: `{path: use}` laid over "nobody".
        self.use: dict[str, dict] = {}
        self.asked: list[str] = []

    def log(self, line: str) -> None:
        self.lines.append(line)

    def feature_on(self, key: str) -> bool:
        return self.on and key == "auto_cleanup"

    def tree_use(self, repo: str, trees: list[dict]) -> dict[str, dict]:
        self.asked.append(repo)
        nobody = {"sessions": [], "last_active_at": None, "lead": None}
        return {tree["path"]: {**nobody, **self.use.get(tree["path"], {})} for tree in trees}


class Farm:
    def __init__(self, tmp: Path, monkeypatch) -> None:
        self.monkeypatch = monkeypatch
        self.main = tmp / "code" / "app"
        self.trees = tmp / "trees" / "app"
        self.main.mkdir(parents=True)
        self.prs: dict[str, dict] = {}
        self.killed: list[str] = []
        self.occupants: dict[str, list[str] | None] = {}
        self.git("init", "-q", "-b", "main")
        (self.main / ".gitignore").write_text(".env\n*.log\nnode_modules\n.venv\ndist/\n__pycache__\ntypes/\n")
        (self.main / "src").mkdir()
        (self.main / "src" / "app.py").write_text("print('hi')\n")
        self.commit(self.main, "start")
        monkeypatch.setattr(create_mod, "kill_sessions", self.killed.extend)
        monkeypatch.setattr(landing_mod, "sweep_occupants", lambda paths, **_kw: {p: self.occupants.get(p, []) for p in paths})
        monkeypatch.setattr(landing_mod, "OCCUPANT_SETTLE_SECONDS", 0)
        monkeypatch.setattr(auto, "SETTLE_POLL_SECONDS", 0.02)
        self.host = Host(self.main)

    def git(self, *args: str, at: Path | None = None) -> str:
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
        done = subprocess.run(["git", "-C", str(at or self.main), *args], check=True, capture_output=True, text=True, env=env)
        return done.stdout.strip()

    def commit(self, where: Path, message: str, age: float = OLD) -> str:
        stamp = f"@{int(time.time() - age)} +0000"
        self.git("add", "-A", at=where)
        env = {**os.environ, "GIT_COMMITTER_DATE": stamp, "GIT_AUTHOR_DATE": stamp}
        who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        subprocess.run(
            ["git", "-C", str(where), *who, "commit", "-q", "--allow-empty", "-m", message],
            check=True,
            env=env,
            capture_output=True,
        )
        return self.git("rev-parse", "HEAD", at=where)

    def tree(self, branch: str, *, work: bool = True, landed: bool = True, age: float = OLD) -> Path:
        """A worktree with one commit of its own, shipped by a merged pull request, untouched for `age`."""
        path = self.trees / branch.replace("/", "-")
        self.git("worktree", "add", "-q", "-b", branch, str(path))
        if work:
            (path / "src" / f"{path.name}.py").write_text("work\n")
            tip = self.commit(path, f"work on {branch}", age)
            if landed:
                self.prs[branch] = {
                    "number": 100 + len(self.prs),
                    "state": "merged",
                    "url": "https://example.com/pull",
                    "merged_at": "2036-01-01T00:00:00Z",
                    "updated_at": "2036-01-01T00:00:00Z",
                    "head_oid": tip,
                    "base_ref": "main",
                    "draft": False,
                }
        self.settle(path, age)
        return path

    def git_dir(self, path: Path) -> Path:
        return Path(self.git("rev-parse", "--absolute-git-dir", at=path))

    def settle(self, path: Path, age: float = OLD) -> None:
        """Make everything in the tree look untouched for `age`."""
        then = time.time() - age
        for folder, _dirs, files in os.walk(path, topdown=False):
            for name in files:
                os.utime(os.path.join(folder, name), (then, then), follow_symlinks=False)
            os.utime(folder, (then, then))
        self.date_reflog(path, then)

    def date_reflog(self, path: Path, at: float) -> None:
        """Every entry `at`. The file itself stays written NOW, which is what `git gc` does to all of them at once."""
        log = self.git_dir(path) / "logs" / "HEAD"
        log.write_text(re.sub(r"> \d+ ", f"> {int(at)} ", log.read_text()))

    def plugin(self) -> WorktreePlugin:
        plugin = WorktreePlugin(self.host, repo_spec(self.main))
        plugin._pr_index.replace(self.prs, time.time())
        self.monkeypatch.setattr(plugin, "_maybe_refresh_prs", lambda *_a, **_k: None)
        return plugin

    def branches(self) -> set[str]:
        return set(self.git("for-each-ref", "--format=%(refname:short)", "refs/heads").splitlines())


def make_farm(tmp_path: Path, monkeypatch) -> Farm:
    monkeypatch.setenv("WORKTREE_ROOT", str(tmp_path / "trees"))
    monkeypatch.setenv("TLDRACK_WORKTREE_PATH", str(tmp_path / "state" / "worktree-prs.json"))
    for name in ("TLDRACK_PR_INDEX_PATH", "TLDRACK_BRIEF_PATH", "WORKTREE_BASE_BRANCH"):
        monkeypatch.delenv(name, raising=False)
    # macOS hands out /var/…, which is /private/var/…: git prints the second.
    return Farm(tmp_path.resolve(), monkeypatch)


@pytest.fixture
def farm(tmp_path, monkeypatch) -> Farm:
    return make_farm(tmp_path, monkeypatch)


def survey(plugin: WorktreePlugin) -> tuple[list[str], dict[str, tuple[str, str]]]:
    found = plugin.auto.survey(limit=None)
    return [row["branch"] for row in found.take], {row["branch"]: (row["code"], row["reason"]) for row in found.keep}


def kept(plugin: WorktreePlugin, branch: str) -> tuple[str, str]:
    take, keep = survey(plugin)
    assert branch not in take, "it would have been removed"
    return keep[branch]


def session(name: str = "wt-done", **fields) -> dict:
    return {"session": name, "state": "free", "attached": False, "exited": False, "inside": True, **fields}


# ── the baseline: what goes ─────────────────────────────────────────────────


def test_a_finished_idle_tree_goes_with_its_branch_and_can_come_back(farm):
    path = farm.tree("feat/done")
    farm.host.use[str(path)] = {"sessions": [session("wt-feat-done", exited=True)]}
    tip = farm.git("rev-parse", "feat/done")
    plugin = farm.plugin()
    account = plugin.auto.run_pass(lambda: True)
    assert (account["removed"], account["stopped"]) == (1, None), farm.host.lines
    assert not path.exists() and farm.branches() == {"main"}
    assert farm.killed == ["wt-feat-done"]
    assert farm.git("rev-parse", "refs/tldrack/archived/feat/done") == tip
    status, _body = plugin.handle_post("/restore-branch", {}, {"branch": "feat/done"})
    assert status == 200 and farm.git("rev-parse", "feat/done") == tip


def test_it_goes_through_the_verb_a_press_uses(farm, monkeypatch):
    farm.tree("feat/done")
    plugin, seen = farm.plugin(), []
    real = plugin._clean_up
    monkeypatch.setattr(plugin, "_clean_up", lambda *args: seen.append((args[0], plugin.busy_reasons())) or real(*args))
    plugin.auto.run_pass(lambda: True)
    # Claimed like a press: a restart waits for it, and a second press is refused.
    assert seen == [("feat/done", ["cleaning up worktree feat/done"])]


def test_no_command_forces_anything(farm, monkeypatch):
    farm.tree("feat/done")
    plugin, ran, real = farm.plugin(), [], create_mod.run_bounded
    monkeypatch.setattr(create_mod, "run_bounded", lambda command, *a, **k: ran.append(command) or real(command, *a, **k))
    assert plugin.auto.run_pass(lambda: True)["removed"] == 1
    assert [command for command in ran if "--force" in command or "-f" in command] == []


# ── every keep rule, each broken alone ───────────────────────────────────────


def branch_of(farm: Farm, path: Path) -> str:
    return farm.git("branch", "--show-current", at=path)


def unland(farm: Farm, path: Path) -> None:
    del farm.prs[branch_of(farm, path)]


def open_pr(farm: Farm, path: Path) -> None:
    farm.prs[branch_of(farm, path)].update(state="open", number=7)


def add_commit(farm: Farm, path: Path) -> None:
    (path / "src" / "more.py").write_text("later\n")
    farm.commit(path, "after the merge")
    farm.settle(path)


def edit_tracked(farm: Farm, path: Path) -> None:
    (path / "src" / "app.py").write_text("print('changed')\n")
    farm.settle(path)


def add_untracked(farm: Farm, path: Path) -> None:
    (path / "notes.txt").write_text("mine\n")
    farm.settle(path)


def hide_untracked(farm: Farm, path: Path) -> None:
    farm.git("config", "status.showUntrackedFiles", "no")
    add_untracked(farm, path)


def ignored(name: str):
    def make(farm: Farm, path: Path) -> None:
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text("x\n")
        farm.settle(path)

    return make


def touch_file(farm: Farm, path: Path) -> None:
    now = time.time() - 3600
    os.utime(path / "src" / "app.py", (now, now))


def drop_file_in_and_out(farm: Farm, path: Path) -> None:
    now = time.time() - 3600
    os.utime(path / "src", (now, now))


def checkout_lately(farm: Farm, path: Path) -> None:
    farm.date_reflog(path, time.time() - 3600)


def hidden(flag: str):
    def breaks(farm: Farm, path: Path) -> None:
        farm.git("update-index", flag, "src/app.py", at=path)
        (path / "src" / "app.py").write_text("an edit no status shows\n")
        farm.settle(path)

    return breaks


def ignored_many(farm: Farm, path: Path) -> None:
    for n in range(6):
        (path / f"run{n}.log").write_text("x\n")
    farm.settle(path)


def git_file(name: str, age: float = 0):
    def make(farm: Farm, path: Path) -> None:
        file, then = farm.git_dir(path) / name, time.time() - age
        file.write_text("")
        os.utime(file, (then, then))

    return make


def lock(farm: Farm, path: Path) -> None:
    farm.git("worktree", "lock", str(path))


def use(**fields):
    return lambda farm, path: farm.host.use.update({str(path): fields})


def occupied(*names: str):
    return lambda farm, path: farm.occupants.update({str(path): list(names)})


def unread_occupants(farm: Farm, path: Path) -> None:
    farm.occupants[str(path)] = None


def lose_git_dir(farm: Farm, path: Path) -> None:
    real = auto.git_dir_of
    farm.monkeypatch.setattr(auto, "git_dir_of", lambda p: None if p == str(path) else real(p))


KEEPS = {
    "not proven landed": (unland, "unproven", "not proven landed in main"),
    "a commit after the merge": (add_commit, "unproven", "not proven landed in main"),
    "an open pull request": (open_pr, "pr", "PR #7 is open"),
    "an uncommitted edit": (edit_tracked, "dirty", "uncommitted"),
    "an untracked file": (add_untracked, "dirty", "untracked"),
    "an untracked file git was told to hide": (hide_untracked, "dirty", "untracked"),
    "an ignored .env": (ignored(".env"), "ignored", "would lose .env"),
    "an ignored .env below": (ignored("src/.env"), "ignored", "would lose src/.env"),
    "an edit git was told to assume away": (hidden("--assume-unchanged"), "hidden", "ignore edits to src/app.py"),
    "an edit git was told to skip": (hidden("--skip-worktree"), "hidden", "ignore edits to src/app.py"),
    "six ignored logs": (ignored_many, "ignored", "would lose run0.log, run1.log, run2.log, run3.log and 2 more"),
    "an ignored log": (ignored("run.log"), "ignored", "would lose run.log"),
    "an ignored folder nobody named": (ignored("types/a.ts"), "ignored", "would lose types/"),
    "a file changed an hour ago": (touch_file, "file_age", "src/app.py changed 1 h ago"),
    "a file removed an hour ago": (drop_file_in_and_out, "file_age", "src changed 1 h ago"),
    "a checkout an hour ago": (checkout_lately, "head_age", "last commit or checkout 1 h ago"),
    "git at work": (git_file("index.lock"), "git_busy", "index.lock"),
    "a lock a killed git left": (git_file("index.lock", 5 * DAY), "git_busy", "git left index.lock in it 5 days ago"),
    "a merge half done": (git_file("MERGE_HEAD"), "git_busy", "MERGE_HEAD"),
    "a git lock": (lock, "locked", "locked in git"),
    "a turn running": (use(sessions=[session(state="busy")]), "turn", "wt-done is working"),
    "a turn waiting for an answer": (use(sessions=[session(state="attention")]), "turn", "wt-done is working"),
    "work left in the background": (use(sessions=[session(state="background")]), "turn", "wt-done is working"),
    "a session nobody can read": (use(sessions=[session(state="unknown")]), "turn", "cannot tell whether wt-done"),
    "a terminal attached": (use(sessions=[session(attached=True)]), "attached", "a terminal is attached to wt-done"),
    "a process inside": (occupied("node", "zsh"), "occupied", "node, zsh running inside"),
    "nobody could list the processes": (unread_occupants, "unknown", "anything runs inside"),
    "a LEAD run": (use(lead="R1 (Big plan)"), "lead", "the unfinished LEAD run R1 (Big plan)"),
    "an agent an hour ago": (use(last_active_at=time.time() - 3600), "session_age", "last agent activity 1 h ago"),
    "a git directory nobody can read": (lose_git_dir, "unknown", "git directory"),
}


@pytest.fixture(scope="module")
def broken(tmp_path_factory):
    """One repository with one tree per rule, each broken in its own way, and one with nothing broken: what a survey says
    of them, and what a pass does. Built once: the trees share nothing a rule reads, so each still fails alone."""
    with pytest.MonkeyPatch.context() as patch:
        farm = make_farm(tmp_path_factory.mktemp("broken"), patch)
        paths = {name: farm.tree(f"feat/k{n}") for n, name in enumerate(KEEPS)}
        farm.tree("feat/whole")
        for name, path in paths.items():
            KEEPS[name][0](farm, path)
        plugin = farm.plugin()
        take, keep = survey(plugin)
        account = plugin.auto.run_pass(lambda: True)
        # Returned, not yielded: a yield would leave these fakes in place for every test after the first.
        return {
            "take": take,
            "keep": {name: keep.get(f"feat/k{n}", ("taken", "")) for n, name in enumerate(KEEPS)},
            "passed": {row["branch"]: row["code"] for row in account["kept"]},
            "branch": {name: f"feat/k{n}" for n, name in enumerate(KEEPS)},
            "there": {name for name, path in paths.items() if path.exists()},
            "branches": farm.branches(),
            "killed": farm.killed,
        }


@pytest.mark.parametrize("name", KEEPS)
def test_it_is_kept_for(broken, name):
    _breaks, code, words = KEEPS[name]
    said, reason = broken["keep"][name]
    assert said == code and words in reason
    # A pass says the same, and leaves it there.
    branch = broken["branch"][name]
    assert broken["passed"].get(branch) == code and name in broken["there"] and branch in broken["branches"]


def test_the_tree_with_nothing_broken_is_the_only_one_that_goes(broken):
    assert broken["take"] == ["feat/whole"]
    assert "feat/whole" not in broken["branches"] and broken["killed"] == []


def test_a_young_commit_keeps_it(farm):
    path = farm.tree("feat/done", age=3 * 3600)
    farm.settle(path)
    assert kept(farm.plugin(), "feat/done") == ("commit_age", "last commit 3 h ago")


def test_a_session_of_the_same_name_elsewhere_is_never_closed(farm):
    path = farm.tree("feat/done")
    farm.host.use[str(path)] = {"sessions": [session("wt-feat-done", inside=False), session("old", exited=True, inside=False)]}
    account = farm.plugin().auto.run_pass(lambda: True)
    assert account["removed"] == 1 and farm.killed == []


def test_the_sessions_that_go_are_the_ones_the_last_question_saw(farm, monkeypatch):
    path = farm.tree("feat/done")
    farm.host.use[str(path)] = {"sessions": [session("reused", exited=True)]}
    plugin = farm.plugin()
    remove = plugin.auto._repo.remove

    def moved_on(branch, removal):
        farm.host.use[str(path)] = {"sessions": [session("ended", exited=True)]}
        return remove(branch, removal)

    plugin.auto._repo = dataclasses.replace(plugin.auto._repo, remove=moved_on)
    assert plugin.auto.run_pass(lambda: True)["removed"] == 1 and farm.killed == ["ended"]


def test_a_path_the_sparse_checkout_left_out_hides_nothing(farm):
    path = farm.tree("feat/done")
    farm.git("update-index", "-q", "--refresh", at=path)  # else the new dates read as an edit, and git leaves the file
    farm.git("sparse-checkout", "set", "--no-cone", "/*", "!/src/app.py", at=path)
    assert not (path / "src" / "app.py").exists()
    farm.settle(path)
    assert survey(farm.plugin())[0] == ["feat/done"]


def test_a_host_that_cannot_say_who_uses_it_keeps_every_tree(farm):
    farm.tree("feat/done")
    farm.host.tree_use = None
    assert kept(farm.plugin(), "feat/done") == ("unknown", "this bridge cannot say who uses it")


def test_a_host_that_fails_to_say_keeps_every_tree(farm):
    farm.tree("feat/done")

    def broken(_repo, _trees):
        raise OSError("database is locked")

    farm.host.tree_use = broken
    assert kept(farm.plugin(), "feat/done")[0] == "unknown"
    assert any("database is locked" in line for line in farm.host.lines)


def test_a_lane_of_an_unfinished_task_group_is_kept_until_the_group_completes(farm):
    farm.tree("feat/done")
    farm.tree("feat/late", landed=False)
    plugin = farm.plugin()
    lanes = [{"branch": branch, "title": branch, "body": "x"} for branch in ("feat/done", "feat/late")]
    body = {"label": "two lanes", "start_sha": farm.git("rev-parse", "main"), "workers": lanes}
    plugin._groups.create(new_group(body, {"parent_id": None, "parent_name": None}))
    assert kept(plugin, "feat/done") == ("task_group", "part of the unfinished task group 'two lanes'")
    group = plugin._groups.views()[0]
    assert auto.unfinished([{**group, "phase": "complete"}]) == {}


def group_of(plugin: WorktreePlugin, farm: Farm, *branches: str) -> None:
    lanes = [{"branch": branch, "title": branch, "body": "x"} for branch in branches]
    body = {"label": "LEAD R1", "start_sha": farm.git("rev-parse", "main"), "workers": lanes}
    plugin._groups.create(new_group(body, {"parent_id": None, "parent_name": None}))


def deliver(plugin: WorktreePlugin, branch: str) -> None:
    """What the group runner's sweep writes once a lane's own pull request merged."""
    group_id = plugin._groups.views()[0]["id"]

    def merged(group: dict) -> None:
        next(w for w in group["workers"] if w["branch"] == branch)["pr_state"] = "merged"

    plugin._groups.change(group_id, merged)


def closed_step(hours: float) -> dict:
    return {"lead": "R1 (Big plan)", "lead_closed_at": time.time() - hours * 3600}


def test_a_finished_step_of_an_open_run_goes_two_days_after_it_closed(farm):
    done, late = farm.tree("lead/r1-s1"), farm.tree("lead/r1-s2", landed=False)
    farm.host.use[str(done)] = closed_step(47)
    farm.host.use[str(late)] = {"lead": "R1 (Big plan)", "lead_closed_at": None}
    plugin = farm.plugin()
    group_of(plugin, farm, "lead/r1-s1", "lead/r1-s2")
    deliver(plugin, "lead/r1-s1")
    assert kept(plugin, "lead/r1-s1") == ("step_age", "its step of LEAD run R1 (Big plan) closed 47 h ago")
    farm.host.use[str(done)] = closed_step(49)
    assert plugin.auto.run_pass(lambda: True)["removed"] == 1
    assert not done.exists() and late.exists()


def test_a_closed_step_whose_lane_the_group_still_waits_for_is_kept(farm):
    path = farm.tree("lead/r1-s1")
    farm.host.use[str(path)] = closed_step(100)
    plugin = farm.plugin()
    group_of(plugin, farm, "lead/r1-s1")
    assert kept(plugin, "lead/r1-s1") == ("task_group", "part of the unfinished task group 'LEAD R1'")


def test_a_delivered_lane_nobody_closed_is_kept(farm):
    """A group that is no LEAD run, and a bridge too old to say when a step closed."""
    path = farm.tree("feat/done")
    farm.tree("feat/late", landed=False)
    plugin = farm.plugin()
    group_of(plugin, farm, "feat/done", "feat/late")
    deliver(plugin, "feat/done")
    assert kept(plugin, "feat/done")[0] == "task_group"
    farm.host.use[str(path)] = {"lead": "R1 (Big plan)"}
    assert kept(plugin, "feat/done")[0] == "lead"


def test_a_longer_wait_of_the_operators_holds_a_closed_step_too(farm):
    path = farm.tree("lead/r1-s1")
    farm.host.use[str(path)] = closed_step(49)
    plugin = farm.plugin()
    plugin.auto.wait.set(72)
    assert kept(plugin, "lead/r1-s1")[0] == "step_age"


def test_a_branch_in_two_groups_is_delivered_only_when_both_say_so():
    done, late = (
        {"label": n, "phase": "working", "workers": [{"branch": "b", "pr_state": s}]} for n, s in (("a", "merged"), ("z", None))
    )
    for groups in ([done, late], [late, done]):
        assert auto.unfinished(groups) == {"b": auto.GroupLane("z", False)}


def test_a_tree_being_made_or_published_is_kept(farm):
    farm.tree("feat/done")
    plugin = farm.plugin()
    plugin._creates.claim("feat/done")
    assert kept(plugin, "feat/done")[0] == "creating"
    plugin._creates.drop("feat/done")
    plugin._pr_jobs.add("feat/done")
    assert kept(plugin, "feat/done") == ("pr", "a pull request is being opened")


def test_absorbed_and_contained_are_not_proof(farm):
    farm.tree("feat/done", landed=False)
    plugin = farm.plugin()
    rows, _error = plugin.auto._repo.rows()
    row = next(row for row in rows if row["branch"] == "feat/done")
    record = next(r for r in plugin.auto._repo.records() if r["branch"] == "feat/done")
    row.update(contained_in="feat/other", absorption={"share": 1.0}, content="measured")
    assert plugin.auto.judge(row, record).code == "unproven"


def test_trees_that_are_not_the_racks_are_named_and_kept(farm, tmp_path):
    farm.tree("feat/done")
    farm.git("worktree", "add", "-q", "-b", "elsewhere", str(tmp_path / "elsewhere"))
    farm.git("worktree", "add", "-q", "--detach", str(farm.trees / "loose"))
    found = farm.plugin().auto.survey(limit=None)
    assert {row["code"] for row in found.keep} == {"outside", "detached"}
    # The main checkout is no worktree to clean, so it is not on either list.
    assert len(found.keep) + len(found.take) == 3


def test_a_tree_whose_folder_is_gone_is_left_to_prune(farm):
    path = farm.tree("feat/done")
    os.rename(path, path.with_name("moved-away"))
    assert kept(farm.plugin(), "feat/done")[0] == "missing"


# ── a branch with no commit of its own ────────────────────────────────────────


@pytest.mark.parametrize(("age", "goes"), [(2 * DAY, False), (4 * DAY, True)])
def test_a_tree_with_no_commit_of_its_own_waits_three_days(farm, age, goes):
    path = farm.tree("feat/empty", work=False, age=age)
    take, keep = survey(farm.plugin())
    assert (take == ["feat/empty"]) is goes
    if not goes:
        assert keep["feat/empty"][1].endswith("and no commit of its own (3 days wait)")
    farm.plugin().auto.run_pass(lambda: True)
    assert path.exists() is not goes


def test_its_wait_is_never_shorter_than_the_operators(farm):
    farm.tree("feat/empty", work=False, age=4 * DAY)
    plugin = farm.plugin()
    plugin.auto.wait.set(24 * 7)
    assert kept(plugin, "feat/empty")[0] in ("head_age", "file_age")


# ── ignored files that may go ──────────────────────────────────────────────


def test_what_a_tool_makes_again_is_not_at_risk(farm):
    path = farm.tree("feat/done")
    for name in ("node_modules/a/index.js", ".venv/bin/python", "dist/app.js", "src/__pycache__/app.pyc"):
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text("x\n")
    farm.settle(path)
    # Fresh caches are not somebody at work either.
    now = time.time()
    os.utime(path / "node_modules" / "a" / "index.js", (now, now))
    assert survey(farm.plugin())[0] == ["feat/done"]


def test_a_link_is_not_at_risk_and_its_target_survives(farm, tmp_path):
    secret = tmp_path / "secret.env"
    secret.write_text("KEY=1\n")
    path = farm.tree("feat/done")
    (path / ".env").symlink_to(secret)
    farm.settle(path)
    assert farm.plugin().auto.run_pass(lambda: True)["removed"] == 1
    assert secret.read_text() == "KEY=1\n"


def test_an_entry_taken_off_the_list_protects_its_files_at_once(farm):
    path = farm.tree("feat/done")
    ignored("types/a.ts")(farm, path)
    settings = farm.main / ".tldrack" / "worktree.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"rebuildable": ["types"]}))
    plugin = farm.plugin()
    assert survey(plugin)[0] == ["feat/done"]
    settings.write_text(json.dumps({"rebuildable": []}))  # the same plugin: no restart
    assert kept(plugin, "feat/done") == ("ignored", "would lose types/")


def test_a_repository_names_its_own_rebuildable_files(farm):
    path = farm.tree("feat/done")
    ignored("types/a.ts")(farm, path)
    settings = farm.main / ".tldrack" / "worktree.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"rebuildable": ["types"]}))
    assert survey(farm.plugin())[0] == ["feat/done"]


def preserving(farm: Farm, *names: str) -> None:
    settings = farm.main / ".tldrack" / "worktree.json"
    settings.parent.mkdir(exist_ok=True)
    settings.write_text(json.dumps({"preserve": list(names)}))


def saved_files(plugin: WorktreePlugin) -> dict[str, str]:
    root = plugin.auto._kept_root
    return {str(file.relative_to(root)): file.read_text() for file in root.rglob("*") if file.is_file()}


def test_named_results_are_copied_out_before_the_tree_goes(farm):
    path = farm.tree("feat/done")
    ignored("types/deep/a.ts")(farm, path)
    preserving(farm, "types")
    tip, plugin = farm.git("rev-parse", "feat/done"), farm.plugin()
    assert survey(plugin)[0] == ["feat/done"] and not plugin.auto._kept_root.exists()  # choosing copies nothing
    assert plugin.auto.run_pass(lambda: True)["removed"] == 1
    assert not path.exists() and saved_files(plugin) == {f"feat-done-{tip[:8]}/types/deep/a.ts": "x\n"}
    line = json.loads(plugin.auto._log_path.read_text())
    assert line["results"].endswith(f"feat-done-{tip[:8]}")


def test_a_file_beside_the_named_results_still_keeps_the_tree(farm):
    path = farm.tree("feat/done")
    ignored("types/a.ts")(farm, path)
    ignored(".env")(farm, path)
    preserving(farm, "types")
    assert kept(farm.plugin(), "feat/done") == ("ignored", "would lose .env")


def test_results_that_cannot_be_copied_keep_the_tree(farm):
    path = farm.tree("feat/done")
    ignored("types/a.ts")(farm, path)
    preserving(farm, "types")
    plugin = farm.plugin()
    plugin.auto._kept_root.parent.mkdir(parents=True, exist_ok=True)
    plugin.auto._kept_root.write_text("a file where the folder belongs")
    account = plugin.auto.run_pass(lambda: True)
    assert account["removed"] == 0 and "could not copy its results out" in account["stopped"]
    assert (path / "types" / "a.ts").exists() and "feat/done" in farm.branches() and farm.killed == []
    assert plugin._archived() == []


def test_results_too_big_to_copy_keep_the_tree(farm, monkeypatch):
    path = farm.tree("feat/done")
    ignored("types/a.ts")(farm, path)
    preserving(farm, "types")
    monkeypatch.setattr(auto, "PRESERVE_MAX_BYTES", 1)
    code, reason = kept(farm.plugin(), "feat/done")
    assert code == "too_big" and reason.startswith("types/: ")


@pytest.mark.parametrize(
    ("entry", "own", "may_go"),
    [
        ("node_modules/", (), True),
        ("a/b/node_modules/", (), True),
        (".ruff_cache/CACHEDIR.TAG", (), True),
        ("dist/", (), True),
        ("dist/keys.json", (), False),  # a tracked dist/ with one ignored file in it
        ("dist", (), False),  # a file of that name
        ("my_node_modules/", (), False),
        (".env", (), False),
        ("runs/", (), False),
        ("uv.lock", ("uv.lock",), True),
        ("a/uv.lock", ("uv.lock",), True),
        ("api/types/", ("api/types",), True),
        ("api/types/a.ts", ("api/types",), True),
        ("api/types-mine/", ("api/types",), False),
        ("web/api/types/", ("api/types",), False),  # a path is a path from the root
    ],
)
def test_is_rebuildable(entry, own, may_go):
    assert auto.is_rebuildable(entry, own) is may_go


# ── one pass ───────────────────────────────────────────────────────────────


def test_a_pass_takes_five_oldest_first_and_says_how_many_wait(farm):
    for n in range(7):
        farm.tree(f"feat/t{n}", age=OLD + n * DAY)
    plugin = farm.plugin()
    account = plugin.auto.run_pass(lambda: True)
    assert (account["removed"], account["waiting"]) == (5, 2)
    assert farm.branches() == {"main", "feat/t0", "feat/t1"}


def test_the_first_surprise_ends_the_pass_and_does_not_end_the_next(farm, monkeypatch):
    for n in range(3):
        farm.tree(f"feat/t{n}", age=OLD + n * DAY)
    plugin, real = farm.plugin(), create_mod.remove_worktree
    stuck = str(farm.trees / "feat-t2")
    monkeypatch.setattr(
        create_mod, "remove_worktree", lambda root, path, s, **k: "fatal: no" if str(path) == stuck else real(root, path, s, **k)
    )
    account = plugin.auto.run_pass(lambda: True)
    assert account["removed"] == 0 and account["stopped"] == "feat/t2: fatal: no"
    # Its branch still holds the tip, so no pin is left to read as a deletion.
    assert farm.git("for-each-ref", "refs/tldrack/archived") == ""
    account = plugin.auto.run_pass(lambda: True)
    assert (account["removed"], account["stopped"]) == (2, None)
    assert [row["reason"] for row in account["kept"]] == ["stopped a pass: fatal: no"]


@pytest.mark.parametrize(
    ("happen", "said"),
    [
        (lambda farm, path: (path / "late.txt").write_text("just now\n"), "uncommitted"),
        # The verb a press uses would take these two: only the automatic rules, asked again, see them.
        (lambda farm, path: (path / ".env").write_text("KEY=1\n"), ".env"),
        (lambda farm, path: farm.host.use.update({str(path): {"sessions": [session(state="busy")]}}), "is working"),
    ],
    ids=["an untracked file", "an ignored file", "a turn"],
)
def test_what_changed_since_the_choice_is_seen_before_anything_goes(farm, monkeypatch, happen, said):
    path = farm.tree("feat/done")
    plugin = farm.plugin()
    real = plugin.auto._repo.remove

    def write_then_remove(branch, removal):
        happen(farm, path)
        return real(branch, removal)

    monkeypatch.setattr(plugin.auto, "_repo", auto.Repository(**{**vars(plugin.auto._repo), "remove": write_then_remove}))
    account = plugin.auto.run_pass(lambda: True)
    assert account["removed"] == 0 and said in account["stopped"]
    assert path.exists() and farm.killed == []


def test_the_whole_decision_is_made_again_inside_the_verb(farm):
    path = farm.tree("feat/done")
    plugin = farm.plugin()
    removal = auto.Removal(judge=lambda _row, _record: "somebody came back")
    assert plugin._auto_remove("feat/done", removal) == "somebody came back"
    assert path.exists() and farm.killed == [] and not removal.removed


def test_an_archived_tip_with_other_commits_keeps_it(farm):
    path = farm.tree("feat/done")
    farm.git("checkout", "-q", "--orphan", "apart")
    apart = farm.commit(farm.main, "apart")
    farm.git("checkout", "-q", "main")
    farm.git("branch", "-q", "-D", "apart")
    farm.git("update-ref", "refs/tldrack/archived/feat/done", apart)
    account = farm.plugin().auto.run_pass(lambda: True)
    assert account["removed"] == 0 and "already exists" in account["stopped"]
    assert path.exists() and farm.killed == []


def test_switching_it_off_stops_a_pass_between_two_trees(farm):
    for n in range(3):
        farm.tree(f"feat/t{n}", age=OLD + n * DAY)
    answers = iter([True, False])
    account = farm.plugin().auto.run_pass(lambda: next(answers))
    assert account["removed"] == 1 and account["stopped"] == "switched off during the pass"


def test_nothing_goes_when_the_log_cannot_be_written(farm):
    path = farm.tree("feat/done")
    plugin = farm.plugin()
    plugin.auto._log_path.mkdir(parents=True)
    account = plugin.auto.run_pass(lambda: True)
    assert account["removed"] == 0 and "could not open the log" in account["stopped"]
    assert path.exists()


def test_a_tree_kept_for_its_files_rests_before_it_is_read_again(farm, monkeypatch):
    path = farm.tree("feat/done")
    ignored("run.log")(farm, path)
    plugin, reads, real = farm.plugin(), [], auto.disk_keep
    monkeypatch.setattr(auto, "disk_keep", lambda p, *a, **k: reads.append(p) or real(p, *a, **k))
    first, second = (plugin.auto.run_pass(lambda: True) for _ in range(2))
    assert len(reads) == 1 and first["kept"] == second["kept"]  # still named, with its reason
    farm.monkeypatch.setattr(plugin.auto, "_clock", lambda: time.time() + auto.RECHECK_SECONDS + 1)
    plugin.auto.run_pass(lambda: True)
    assert len(reads) == 2


def test_a_real_process_inside_is_seen(farm, monkeypatch):
    path = farm.tree("feat/done")
    monkeypatch.undo()
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], cwd=path)
    try:
        with create_mod.low_priority():  # as a pass asks
            assert landing_mod.sweep_occupants([str(path)])[str(path)]
    finally:
        process.kill()
        process.wait()


# ── what it says ─────────────────────────────────────────────────────────────


def test_every_removal_is_one_line_and_the_view_counts_today(farm):
    farm.tree("feat/done")
    farm.tree("feat/busy")
    farm.host.use[str(farm.trees / "feat-busy")] = {"sessions": [session("wt-busy", state="busy")]}
    plugin = farm.plugin()
    plugin.auto.run_pass(lambda: True)
    lines = [json.loads(line) for line in plugin.auto._log_path.read_text().splitlines()]
    assert [(line["branch"], line["how"], line["pr"]) for line in lines] == [("feat/done", "pr", 100)]
    assert lines[0]["archived"] == "refs/tldrack/archived/feat/done"
    # A bridge started later reads both back.
    view = farm.plugin().auto.view()
    assert view["today"] == 1 and view["removed"][0]["branch"] == "feat/done"
    assert [(row["branch"], row["reason"]) for row in view["last_pass"]["kept"]] == [("feat/busy", "wt-busy is working")]


def test_yesterdays_removals_are_not_todays(farm):
    log = farm.plugin().auto._log_path
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(json.dumps({"at": time.time() - 2 * DAY, "branch": "old"}) + '\n{"cut short')
    assert farm.plugin().auto.view()["today"] == 0


def test_its_pins_are_told_from_forced_ones(farm):
    farm.tree("feat/done")
    farm.git("update-ref", "refs/tldrack/archived/by-hand", farm.git("rev-parse", "main"))
    plugin = farm.plugin()
    plugin.auto.run_pass(lambda: True)
    assert {row["branch"]: row.get("auto", False) for row in plugin._archived()} == {"feat/done": True, "by-hand": False}


# ── the dry run ──────────────────────────────────────────────────────────────


def run_preview(plugin: WorktreePlugin) -> dict:
    assert plugin.handle_post("/auto-cleanup", {}, {"action": "preview"})[0] == 202
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        preview = plugin.handle_get("/auto-cleanup", {})[1]["preview"]
        if preview["status"] != "running":
            return preview
        time.sleep(0.05)
    raise AssertionError("the dry run never ended")


def test_a_dry_run_names_every_tree_and_changes_nothing(farm):
    for n in range(7):
        farm.tree(f"feat/t{n}")
    ignored("run.log")(farm, farm.trees / "feat-t0")
    farm.host.on = False  # it is what an operator reads BEFORE switching anything on
    before = (farm.git("for-each-ref"), farm.git("worktree", "list"))
    preview = run_preview(farm.plugin())
    assert preview["status"] == "ready"
    # Past a pass's five, so every candidate is on it.
    assert len(preview["take"]) == 6
    assert [(row["branch"], row["reason"]) for row in preview["keep"]] == [("feat/t0", "would lose run.log")]
    assert (farm.git("for-each-ref"), farm.git("worktree", "list")) == before
    assert farm.killed == [] and not farm.plugin().auto._log_path.exists()


# ── the wait, the routes and the timer ─────────────────────────────────────────


@pytest.mark.parametrize("bad", [0, -1, True, "24", 1.5, None, auto.WAIT_HOURS_MAX + 1])
def test_a_wait_that_is_no_number_of_hours_is_refused(farm, bad):
    plugin = farm.plugin()
    assert plugin.handle_post("/auto-cleanup", {}, {"wait_hours": bad})[0] == 400
    assert plugin.auto.view()["wait_hours"] == 24


def test_the_wait_is_kept_and_used(farm):
    farm.tree("feat/done", age=2 * DAY)
    plugin = farm.plugin()
    assert survey(plugin)[0] == ["feat/done"]
    assert plugin.handle_post("/auto-cleanup", {}, {"wait_hours": 72})[1]["wait_hours"] == 72
    assert kept(farm.plugin(), "feat/done")[0] == "commit_age"


def test_the_wait_is_offered_to_the_bridges_list_of_settings_and_saved_as_the_page_saves_it(farm, monkeypatch):
    offers = []
    farm.host.offer_settings = lambda name, read: offers.append((name, read))
    monkeypatch.setattr(RepoRouter, "_start_auto_cleanup", lambda self: object())
    monkeypatch.setattr(repos, "resolve_repos", lambda *_args, **_kwargs: ([repo_spec(farm.main)], []))
    RepoRouter(farm.host)
    [(name, read)] = offers
    [entry] = read()
    assert (name, entry["key"], entry["value"], entry["default"]) == ("worktree", "auto_cleanup_wait_hours", 24, 24)
    listed = json.loads(
        (Path(__file__).resolve().parents[3] / "schemas/tests/fixtures/settings-keys.json").read_text(encoding="utf-8")
    )["plugins"]
    assert [f"{name}.{entry['key']}"] == [key for key in listed if key.startswith("worktree.")]
    assert (entry["min"], entry["max"]) == (1, auto.WAIT_HOURS_MAX)
    entry["apply"](72, {})
    assert read()[0]["value"] == 72 and farm.plugin().auto.wait.get() == 72
    with pytest.raises(ValueError):
        entry["apply"](0, {})
    assert entry["ordinary"](24, 72) and not entry["ordinary"](24, 1), "waiting less takes worktrees sooner"


def test_the_route_turns_nothing_on(farm):
    status, _body = farm.plugin().handle_post("/auto-cleanup", {}, {"on": True})
    assert status == 400


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


class Unit:
    def __init__(self) -> None:
        self.passes = 0

    def run_pass(self, _still_on) -> None:
        self.passes += 1


def test_the_timer_runs_nothing_while_it_is_off_and_waits_after_it_goes_on():
    clock, units, on = Clock(), [Unit(), Unit()], [False]
    loop = auto.AutoCleanupLoop(units, switched_on=lambda: on[0], clock=clock)
    loop.tick()
    clock.now += 10 * auto.PASS_SECONDS
    loop.tick()
    assert [unit.passes for unit in units] == [0, 0] and loop.next_pass_at is None
    on[0] = True
    loop.tick()
    assert [unit.passes for unit in units] == [0, 0], "time to change one's mind"
    clock.now += auto.FIRST_PASS_SECONDS
    loop.tick()
    loop.tick()
    assert [unit.passes for unit in units] == [1, 0]
    clock.now += auto.PASS_SECONDS
    loop.tick()
    assert [unit.passes for unit in units] == [1, 1], "each repository in turn"
    loop.stop()
    clock.now += auto.PASS_SECONDS
    loop.tick()
    assert [unit.passes for unit in units] == [1, 1]


def test_only_a_host_with_the_switch_and_the_answers_gets_a_timer(farm, monkeypatch):
    started = []
    monkeypatch.setattr(auto.AutoCleanupLoop, "start", lambda self: started.append(self))
    router = RepoRouter(farm.host)
    assert len(started) == 1 and router.handle_get("/branches", {})[1]["auto_cleanup"]["on"] is True
    router.close()
    assert not started[0].on()
    farm.host.tree_use = None
    assert RepoRouter(farm.host).handle_get("/branches", {})[1]["auto_cleanup"]["on"] is False
    assert len(started) == 1


def test_a_pass_is_patient_and_nothing_else_is(monkeypatch):
    given = []
    monkeypatch.setattr(
        create_mod.subprocess,
        "run",
        lambda *_a, timeout, **_k: given.append(timeout) or SimpleNamespace(returncode=0, stdout="", stderr=""),
    )
    with create_mod.low_priority():
        create_mod.run_bounded(["lsof"], 4)
    create_mod.run_bounded(["lsof"], 4)
    assert given == [40, 4]


def test_a_pass_runs_niced_and_nothing_else_does():
    seen = {}

    def priority(key: str) -> None:
        seen[key] = create_mod.run_bounded(["sh", "-c", "ps -o nice= -p $$"], 60)[1].strip()

    with create_mod.low_priority():
        priority("pass")
        other = threading.Thread(target=priority, args=("a request beside it",))
        other.start()
        other.join()
    priority("after")
    assert int(seen["pass"]) > int(seen["after"]) == int(seen["a request beside it"])
