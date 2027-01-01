"""Where a merged result worked (`tldrack/project_map/merge_scope.py`): what git says of its merge commit, off repositories made here,
and that everything git cannot say stays unsaid. The stores and the routes are the real ones (`test_map_routes.py` `World`)."""

import os
import subprocess
import sys
import time

import pytest
from lead_fakes import H1, H2
from test_map_catch_up import ask as changes_since
from test_map_catch_up import pages
from test_map_routes import KITES, OPERATOR, World
from test_map_run_sources import MERGED, PR
from test_map_store import git, make_repository

from tldrack.project_map import merge_scope, wire
from tldrack.project_map.merge_scope import Landing, changed_paths, fold_paths, landing_commits
from tldrack.short_commands import read_bounded


@pytest.fixture
def world(tmp_path, monkeypatch):
    built = World(tmp_path, monkeypatch)
    built.project = built.enroll()["id"]
    yield built
    built.httpd.shutdown()
    built.httpd.server_close()


@pytest.fixture
def boats(world):
    return Repo(world.rows[0]["path"])


@pytest.fixture
def asked(monkeypatch):
    """The commits of each call of git, in order."""
    calls = []

    def noted(root, commits):
        calls.append(sorted(commits))
        return changed_paths(root, commits)

    monkeypatch.setattr(merge_scope, "changed_paths", noted)
    return calls


class Repo:
    """A repository with a branch for each change. `merge` answers the commit that a pull request would have been merged as."""

    def __init__(self, path):
        self.path = path
        self.made = 0

    def head(self):
        said = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.path, check=True, capture_output=True, timeout=30)
        return said.stdout.decode().strip()

    def write(self, *names, text="A fold.\n"):
        for name in names:
            path = os.path.join(self.path, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as file:
                file.write(f"{name}: {text}")

    def merge(self, *names, squash=False, change=None):
        self.made += 1
        branch = f"work-{self.made}"
        git("checkout", "-q", "-b", branch, cwd=self.path)
        self.write(*names, text=f"Change {self.made}.\n")
        if change is not None:
            change()
        git("add", "-A", cwd=self.path)
        git("commit", "-q", "-m", branch, cwd=self.path)
        git("checkout", "-q", "main", cwd=self.path)
        git("commit", "-q", "--allow-empty", "-m", "main went on", cwd=self.path)
        if squash:
            git("merge", "-q", "--squash", branch, cwd=self.path)
            git("commit", "-q", "-m", "squashed", cwd=self.path)
        else:
            git("merge", "-q", "--no-ff", "-m", "merged", branch, cwd=self.path)
        return self.head()


def landings(repo, *pulls):
    """What is found of pull requests that were merged into main, once main was fetched."""
    git("update-ref", "refs/remotes/origin/main", "main", cwd=repo.path)
    return landing_commits(repo.path, [Landing(*pull) for pull in pulls])


def when(repo, commit):
    return int(said(repo, "show", "-s", "--format=%ct", commit))


def said(repo, *asked):
    return subprocess.run(["git", *asked], cwd=repo.path, check=True, capture_output=True, text=True, timeout=30).stdout.strip()


def test_a_pull_request_is_what_landed_and_not_its_last_commit(boats):
    """Its last commit caught up with main, so against its own first parent it lists what others did."""

    git("checkout", "-q", "-b", "work", cwd=boats.path)
    boats.write("hull/mine.txt")
    git("add", "-A", cwd=boats.path)
    git("commit", "-q", "-m", "the work", cwd=boats.path)
    git("checkout", "-q", "main", cwd=boats.path)
    boats.write("others/theirs.txt")
    git("add", "-A", cwd=boats.path)
    git("commit", "-q", "-m", "others", cwd=boats.path)
    git("checkout", "-q", "work", cwd=boats.path)
    git("merge", "-q", "--no-ff", "-m", "catch up", "main", cwd=boats.path)
    head = boats.head()
    git("checkout", "-q", "main", cwd=boats.path)
    git("merge", "-q", "--no-ff", "-m", "merged", "work", cwd=boats.path)
    commit = boats.head()
    assert changed_paths(boats.path, [head])[head] == ["others/theirs.txt"]
    found = landings(boats, (7, head, "main", when(boats, commit)))
    assert found == {7: commit} and changed_paths(boats.path, found.values())[commit] == ["hull/mine.txt"]


def test_a_squash_is_known_by_its_number_at_the_time_of_the_merge_and_only_when_it_is_the_one(boats, monkeypatch):
    boats.merge("hull/a.txt", squash=True)
    git("commit", "-q", "--amend", "-m", "Fold a hull (#7)", cwd=boats.path)
    first, at = boats.head(), when(boats, "HEAD")
    gone = "a" * 40
    assert landings(boats, (7, gone, "main", at)) == {7: first}
    assert landings(boats, (7, gone, "main", at + 3600)) == {}, "something else at another time says that number"
    assert landings(boats, (8, gone, "main", at)) == {}
    monkeypatch.setenv("GIT_COMMITTER_DATE", f"@{at + 7200} +0000")
    git("commit", "-q", "--allow-empty", "-m", "Again (#7)", cwd=boats.path)
    assert landings(boats, (7, gone, "main", at)) == {}, "two say that number, and only one of them fits"


def test_the_merge_of_a_head_comes_before_a_commit_that_says_its_number(boats):
    commit = boats.merge("hull/a.txt")
    boats.merge("sail/a.txt", squash=True)
    git("commit", "-q", "--amend", "-m", "After that (#7)", cwd=boats.path)
    assert landings(boats, (7, said(boats, "rev-parse", f"{commit}^2"), "main", when(boats, "HEAD"))) == {7: commit}


def test_a_rebase_merge_has_no_commit_that_is_known_to_be_it(boats):
    """Its commits are new ones on main: none has the head as a parent, and none says the number."""
    git("checkout", "-q", "-b", "work", cwd=boats.path)
    for name in ("hull/a.txt", "hull/b.txt"):
        boats.write(name)
        git("add", "-A", cwd=boats.path)
        git("commit", "-q", "-m", name, cwd=boats.path)
    head = boats.head()
    git("checkout", "-q", "main", cwd=boats.path)
    git("commit", "-q", "--allow-empty", "-m", "main went on", cwd=boats.path)
    git("cherry-pick", "main..work", cwd=boats.path)
    assert landings(boats, (7, head, "main", when(boats, "HEAD"))) == {}


def test_only_the_branch_that_it_was_merged_into_is_asked_and_in_one_read(boats, monkeypatch):
    commit = boats.merge("hull/a.txt")
    head, at = said(boats, "rev-parse", f"{commit}^2"), when(boats, commit)
    for name in ("release", "next/main"):
        git("update-ref", f"refs/remotes/origin/{name}", "main~1", cwd=boats.path)
    reads = []
    monkeypatch.setattr(merge_scope, "read_bounded", lambda argv, **more: reads.append(argv) or read_bounded(argv, **more))
    assert landings(boats, (7, head, "main", at), (8, head, "release", at), (9, head, "next/main", at)) == {7: commit}
    git("update-ref", "refs/remotes/origin/main", "main~1", cwd=boats.path)
    git("update-ref", "refs/remotes/origin/next/main", "main", cwd=boats.path)
    assert landing_commits(boats.path, [Landing(7, head, "main", at)]) == {}, "a branch whose name ends in main is not main"
    assert len(reads) == 2 and not {"fetch", "pull", "remote"} & {word for argv in reads for word in argv}


def test_a_merge_that_was_not_fetched_or_a_branch_with_another_name_is_not_known(boats, tmp_path):
    commit = boats.merge("hull/a.txt")
    pull = Landing(7, said(boats, "rev-parse", f"{commit}^2"), "main", when(boats, commit))
    assert landing_commits(boats.path, [pull]) == {}
    assert landings(boats, pull) == {7: commit}
    for base in ("other", "*", "ma?n", "", "main\x00"):
        assert landing_commits(boats.path, [pull._replace(base=base)]) == {}
    assert landing_commits(str(tmp_path / "nothing"), [pull]) == {}


def merged_step(world, step_id, commit, **more):
    world.step(step_id, f"Fold {step_id}")
    world.close(step_id, {**MERGED, "commit": commit, **more})


def results(world, project=None, run_id=None):
    """The results of a run by title, as a page shows them after the run was read."""
    project = project or world.project
    page = world.select(project, world.run_ref(project, run_id), limit=100)
    return {record["title"]: record for record in page["records"] if record["kind"] == "result"}


def scope(commit, *paths):
    return {"paths": sorted(paths), "revision": commit, "conditions": None}


# ── What git says ─────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("squash", [False, True])
def test_a_merge_says_what_its_branch_changed_and_not_what_main_had(world, boats, squash):
    boats.merge("before/it.txt")
    commit = boats.merge("hull/keel.txt", "sail/a b.txt", "sail/größe-帆.txt", squash=squash)
    boats.merge("after/it.txt")
    merged_step(world, "S1", commit)
    result = results(world)["Fold S1"]
    assert result["scope"] == scope(commit, "hull/keel.txt", "sail/a b.txt", "sail/größe-帆.txt")
    assert result["proof"] == {"kind": "merge", "head": H1, "commit": commit, "pr": PR, "by_hand": False}


def test_a_rename_has_both_names_and_a_deleted_file_its_own(world, boats):
    boats.merge("old/keel.txt", "old/rope.txt")

    def moves():
        os.makedirs(os.path.join(boats.path, "new"))
        git("mv", "old/keel.txt", "new/keel.txt", cwd=boats.path)
        git("rm", "-q", "old/rope.txt", cwd=boats.path)

    commit = boats.merge(change=moves)
    merged_step(world, "S1", commit)
    assert results(world)["Fold S1"]["scope"] == scope(commit, "new/keel.txt", "old/keel.txt", "old/rope.txt")


def test_the_settings_of_a_repository_and_of_the_bridge_change_nothing(world, boats, monkeypatch):
    for name, value in (
        ("log.diffMerges", "combined"),
        ("diff.renames", "copies"),
        ("diff.relative", "true"),
        ("core.quotePath", "true"),
    ):
        git("config", name, value, cwd=boats.path)
    commit = boats.merge("sail/größe.txt")
    monkeypatch.setenv("GIT_DIR", str(make_repository(world.tmp_path / "other") / ".git"))
    assert changed_paths(boats.path, [commit]) == {commit: ["sail/größe.txt"]}


def test_a_file_named_like_a_commit_or_a_status_is_a_file(boats):
    first = boats.merge("a" * 40, "M", "D/A")
    second = boats.merge("hull/b.txt")
    found = changed_paths(boats.path, [first, second, "e" * 40])
    assert {commit: sorted(paths) for commit, paths in found.items()} == {
        first: sorted(["a" * 40, "M", "D/A"]),
        second: ["hull/b.txt"],
    }


def test_only_a_whole_commit_id_reaches_git(boats, monkeypatch):
    sent = []
    monkeypatch.setattr(merge_scope, "read_bounded", lambda argv, *, given, **_: sent.append((argv, given)))
    assert changed_paths(boats.path, ["--output=/x", "HEAD", "a" * 39, "a" * 40 + "\n", "b" * 40]) == {}
    ((argv, given),) = sent
    assert given == b"b" * 40 + b"\n" and not any("b" * 40 in word for word in argv)


def test_what_cannot_be_said_is_left_out_and_the_rest_stays(world, boats):
    secret = "ghp_" + "a1B2c3D4e5" * 4
    commit = boats.merge(
        "hull/keel.txt",
        f"hull/{secret}.txt",
        "hull/two\nlines.txt",
        "hull/ends with a space ",
        "d/" + "x" * 200 + "/" + "y" * 200,
    )
    alone = boats.merge(f"sail/{secret}.txt")
    merged_step(world, "S1", commit)
    merged_step(world, "S2", alone)
    found = results(world)
    assert found["Fold S1"]["scope"] == scope(commit, "hull/keel.txt")
    assert found["Fold S2"]["scope"] is None


# ── More files than there is room for ─────────────────────────────────────────────────────────────────────────────


def test_a_large_merge_is_folded_into_its_areas_and_loses_none(world, boats):
    names = [f"ui/src/map/part{n}.ts" for n in range(12)] + [f"bridge/tests/test_{n}.py" for n in range(12)]
    commit = boats.merge(*names, "README.md", "docs/map.md", "lab/one/two/three/deep.py")
    merged_step(world, "S1", commit)
    shown = results(world)["Fold S1"]["scope"]
    # The deepest is folded as far as it takes, and nothing that fits after that.
    assert shown == scope(
        commit,
        "README.md",
        "docs/map.md",
        "lab/one/two/three",
        "ui/src/map",
        *(name for name in names if name.startswith("bridge")),
    )


def test_folding_goes_deepest_first_and_never_further_than_it_has_to():
    assert fold_paths(["a/b", "a", "c"], 3) == ["a", "a/b", "c"]
    assert fold_paths(["a/b/c", "a/b/d", "a/e", "f"], 3) == ["a/b", "a/e", "f"]
    assert fold_paths(["a/1", "b/1", "b/2", "c/1"], 3) == ["a/1", "b", "c/1"]
    assert fold_paths(["a/1", "b/1", "c"], 3) == ["a/1", "b/1", "c"]
    assert fold_paths(["a", "a/1", "b/1"], 2) == ["a", "b/1"]
    many = [f"area{n % 20}/{n}/{n}.txt" for n in range(40_000)]
    started = time.monotonic()
    assert fold_paths(many) == sorted({name.split("/")[0] for name in many})
    assert time.monotonic() - started < 5


def test_a_merge_over_more_places_than_there_is_room_for_says_nothing(world, boats):
    merged_step(world, "S1", boats.merge(*(f"area{n}/it.txt" for n in range(21))))
    assert results(world)["Fold S1"]["scope"] is None


# ── What is not known ─────────────────────────────────────────────────────────────────────────────────────────────


def test_what_git_does_not_have_says_nothing_and_takes_nothing_from_the_others(world, boats):
    root = boats.head()
    git("commit", "-q", "--allow-empty", "-m", "nothing", cwd=boats.path)
    nothing = boats.head()
    commit = boats.merge("hull/keel.txt")
    for step_id, each in (("S1", "d" * 40), ("S2", root), ("S3", nothing), ("S4", commit), ("S5", "f" * 40)):
        merged_step(world, step_id, each)
    found = results(world)
    assert {title: record["scope"] for title, record in found.items()} == {
        "Fold S1": None,
        "Fold S2": None,  # its parent is not here, as at the end of a shallow clone: all its files are not what it changed
        "Fold S3": None,
        "Fold S4": scope(commit, "hull/keel.txt"),
        "Fold S5": None,
    }
    assert {record["proof"]["kind"] for record in found.values()} == {"merge"}
    assert {record["limits"] for record in found.values()} == {None}


def test_a_repository_that_is_gone_is_no_error(tmp_path):
    assert changed_paths(str(tmp_path / "gone"), ["a" * 40]) == {}
    assert changed_paths(str(tmp_path), ["a" * 40]) == {}


def test_a_git_that_hangs_floods_or_is_not_there_says_nothing(world, boats, monkeypatch):
    commit = boats.merge("hull/keel.txt")
    merged_step(world, "S1", commit)
    monkeypatch.setattr(merge_scope, "GIT_MAX_BYTES", 10)
    assert results(world)["Fold S1"]["scope"] is None
    monkeypatch.undo()

    folder = world.tmp_path / "bin"
    folder.mkdir()
    (folder / "git").write_text("#!/bin/sh\nexec sleep 30\n")
    (folder / "git").chmod(0o755)
    with monkeypatch.context() as patched:
        patched.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
        patched.setattr(merge_scope, "GIT_TIMEOUT_SECONDS", 0.2)
        started = time.monotonic()
        assert changed_paths(boats.path, [commit]) == {}
        assert time.monotonic() - started < 10
    with monkeypatch.context() as patched:
        patched.setenv("PATH", str(world.tmp_path / "nothing"))
        assert changed_paths(boats.path, [commit]) == {}


def test_a_bounded_read_takes_a_long_input_and_answers_none_unless_it_has_all():
    given = b"x" * 1_000_000
    echo = [sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read())"]
    assert read_bounded(echo, given=given, most=len(given), timeout=30) == given
    assert read_bounded(echo, given=given, most=len(given) - 1, timeout=30) is None
    assert read_bounded([sys.executable, "-c", "print('half'); raise SystemExit(1)"], given=b"", most=100, timeout=30) is None


def test_a_report_a_claim_and_a_step_closed_by_hand_without_a_commit_have_no_scope(world, boats, asked):
    commit = boats.merge("hull/keel.txt")
    world.report("S1", text=f"It is in hull/keel.txt at {commit}.", title="Look at hull/keel.txt")
    world.step("S2", "Fold hull/keel.txt")
    world.close("S2", merge="open")
    world.step("S3", "By hand")
    world.close("S3", {"pr": None, "url": None, "head": H1, "commit": None, "by": "by hand"})
    world.step("S4", "Another commit")
    world.close("S4", {**MERGED, "head": H2, "commit": commit})
    found = results(world)
    assert {title: (record["proof"]["kind"], record["scope"]) for title, record in found.items()} == {
        "Look at hull/keel.txt": ("report", None),
        "Fold hull/keel.txt": ("claim", None),
        "By hand": ("merge", None),
        "Another commit": ("claim", None),
    }
    assert asked == []


# ── What is kept of it ────────────────────────────────────────────────────────────────────────────────────────────


def test_a_second_read_adds_nothing_and_asks_git_nothing_even_when_the_commit_is_gone(world, boats, asked, monkeypatch):
    first, second = boats.merge("hull/keel.txt"), boats.merge("sail/jib.txt")
    merged_step(world, "S1", first)
    merged_step(world, "S2", second)
    before, kept = results(world), world.events()
    assert asked == [sorted([first, second])], "one process for the run"
    assert results(world) == before and world.events() == kept and len(asked) == 1
    monkeypatch.setattr(merge_scope, "read_bounded", lambda *_, **__: None)
    third = "c" * 40
    merged_step(world, "S3", third)
    after = results(world)
    assert asked[1:] == [[third]], "only what is not known yet"
    assert {title: after[title] for title in before} == before and after["Fold S3"]["scope"] is None


def test_a_result_stored_without_a_scope_gets_one_more_version_and_then_none(world, boats, monkeypatch):
    commit = boats.merge("hull/keel.txt")
    merged_step(world, "S1", commit)
    with monkeypatch.context() as patched:
        patched.setattr(merge_scope, "changed_paths", lambda *_: {})
        old, kept = results(world)["Fold S1"], world.events()
        assert old["scope"] is None and results(world)["Fold S1"] == old and world.events() == kept
    new = results(world)["Fold S1"]
    assert new["scope"] == scope(commit, "hull/keel.txt") and world.events() == kept + 1
    assert {**new, "rev": None, "observed_at": None, "scope": None} == {**old, "rev": None, "observed_at": None}
    assert results(world)["Fold S1"] == new and world.events() == kept + 1


def test_a_proof_of_another_commit_is_looked_up_anew(world, boats):
    first, second = boats.merge("hull/keel.txt"), boats.merge("sail/jib.txt")
    merged_step(world, "S1", first)
    assert results(world)["Fold S1"]["scope"] == scope(first, "hull/keel.txt")
    world.close("S1", {**MERGED, "commit": "c" * 40})
    assert results(world)["Fold S1"]["scope"] is None
    world.close("S1", {**MERGED, "commit": second})
    assert results(world)["Fold S1"]["scope"] == scope(second, "sail/jib.txt")


# ── Who reads it ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_two_merges_in_different_directories_come_back_from_changes_since_with_different_paths(world, boats):
    hull, sail = boats.merge("hull/keel.txt"), boats.merge("sail/jib.txt", "sail/main.txt")
    merged_step(world, "S1", hull)
    world.run_id = world.start("Another run", repo=world.rows[0]["key"])
    merged_step(world, "S2", sail)
    rows = pages(world, changes_since(world))
    found = {row["item"]["title"]: row["item"]["scope"] for row in rows if row["kind"] == "verified"}
    assert found == {"Fold S1": scope(hull, "hull/keel.txt"), "Fold S2": scope(sail, "sail/jib.txt", "sail/main.txt")}


def test_two_projects_with_the_same_paths_each_have_their_own(world, boats):
    kites, other = Repo(world.rows[1]["path"]), world.enroll(KITES, "Kites")["id"]
    ours, theirs = boats.merge("src/fold.txt"), kites.merge("src/fold.txt", squash=True)
    run = world.run_id
    merged_step(world, "S1", ours)
    merged_step(world, "S2", theirs)  # a commit of the other repository is one that is not here
    world.run_id = world.start("Fold the kites", repo=KITES)
    merged_step(world, "S1", theirs)
    assert {title: each["scope"] for title, each in results(world, run_id=run).items()} == {
        "Fold S1": scope(ours, "src/fold.txt"),
        "Fold S2": None,
    }
    assert results(world, other)["Fold S1"]["scope"] == scope(theirs, "src/fold.txt")


def test_work_on_the_same_files_is_not_linked_or_settled_by_it_and_a_search_finds_it(world, boats):
    for n in range(5):
        merged_step(world, f"S{n}", boats.merge("src/fold.txt", squash=n % 2 == 0))
    page = world.select(world.project, world.run_ref(world.project), limit=100)
    assert {edge["relation"] for edge in page["edges"]} == {"part_of"}
    assert {edge["basis"] for edge in page["edges"]} == {"stored_id", "verified_merge"}
    records = [record for record in page["records"] if record["kind"] == "result"]
    assert len(records) == 5 and not any(wire.can_settle(record) for record in records)
    found = world.ask_map({"op": "search", "project": world.project, "text": "SRC/fold", "known_at": None}, headers=OPERATOR)
    assert {record["id"] for record in found["records"]} == {record["id"] for record in records}
