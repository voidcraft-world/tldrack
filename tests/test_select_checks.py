"""scripts/select_checks.py: what a change runs, on this tree's real projects, and what `ci-ok` makes of the run."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ci_osv
import select_checks
from project_reads import Tree
from projects import ROOT
from select_checks import Change, Selection, changed, for_event, select, summary, verdict

TREE = Tree(ROOT)


def of(*paths: str, listed: bool = False, before: dict[str, str] | None = None) -> Selection:
    """The selection for a change to these files of this tree."""
    return select(TREE, [Change(path, listed) for path in paths], (before or {}).get)


def jobs(chosen: Selection) -> set[str]:
    return {job for job, runs in chosen.run.items() if runs}


ALWAYS = {"purity", "lint"}


def test_a_document_runs_what_always_runs_and_the_suites_that_read_it():
    assert jobs(of("docs/TESTING.md")) == ALWAYS
    card = of("docs/VERIFIER.md")
    assert jobs(card) == ALWAYS | {"python"} and card.python == {"lab", "plugins/laya"}
    same = {"README.md": (ROOT / "README.md").read_text()}
    assert not {"journeys", "codeql", "install", "size"} & jobs(of("README.md", before=same))
    guide = of(".claude/skills/lead/SKILL.md")
    assert "bridge" in guide.python and "journeys" not in jobs(guide), "the bridge's tests read this one"


def test_one_plugin_runs_its_own_suite_and_no_browser():
    chosen = of("plugins/worktree/worktree/ship.py")
    assert chosen.python == {"plugins/worktree"} and not chosen.node
    assert jobs(chosen) == ALWAYS | {"python", "codeql"} and chosen.languages == {"python"}


def test_a_plugin_whose_source_the_bridges_tests_read_runs_them_too():
    assert of("plugins/devices/devices_plugin/disk.py").python == {"bridge", "plugins/devices"}
    assert of("plugins/devices/tests/test_disk.py").python == {"plugins/devices"}


def test_the_bridge_runs_its_suite_its_readers_and_the_journeys():
    chosen = of("bridge/tldrack/main.py")
    assert {"bridge", "lab"} <= chosen.python, "the lab imports the bridge"
    assert {"python", "journeys", "codeql"} <= jobs(chosen)


def test_the_schemas_run_every_project_that_depends_on_them():
    chosen = of("schemas/src/index.ts")
    assert {"schemas", "ui"} <= chosen.node, "ui installs them with `file:../schemas`"
    assert {"journeys", "size", "release-install"} <= jobs(chosen)


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/size.yml",
        ".github/dependabot.yml",
        "scripts/select_checks.py",
        "scripts/first_run.py",
        "bridge/uv.lock",
        "lab/.gitignore",
        "ui/package-lock.json",
        "android/gradle/libs.versions.toml",
        "a-new-directory" + "/thing.xyz",  # in two parts, or this file would be one that names it
        "tests" + "/a-new-baseline.json",
    ],
)
def test_what_decides_the_checks_or_belongs_to_nothing_runs_everything(path):
    chosen = of("docs/INSPIRATIONS.md", path)
    assert all(chosen.run.values()) and path in chosen.everything
    assert {"bridge", "lab", "plugins/worktree"} <= chosen.python and chosen.node == {"schemas", "ui"}
    assert chosen.languages == set(select_checks.ALL_LANGUAGES) and "lab" in chosen.newest


@pytest.mark.parametrize("pattern", ci_osv.LOCKFILES)
@pytest.mark.parametrize("directory", ["", "bridge/", "docs/", "plugins/laya/runtime/"])
def test_no_lockfile_the_advisories_are_read_from_changes_unscanned(directory, pattern):
    path = directory + pattern.replace("*", "-dev")
    assert of(path).run["osv"], path


def test_no_change_at_all_is_a_diff_that_was_not_read():
    assert of().everything


def test_android_and_a_manifest_and_the_quickstart():
    assert jobs(of("android/app/src/main/AndroidManifest.xml")) == ALWAYS | {"android"}
    assert "install" in jobs(of("bridge/pyproject.toml")) and "install" not in jobs(of("bridge/tldrack/main.py"))
    readme = (ROOT / "README.md").read_text()
    assert "install" not in jobs(of("README.md", before={"README.md": readme + "\nmore prose\n"}))
    was = readme.replace("uv tool install", "uv tool install --force")
    assert was != readme and "install" in jobs(of("README.md", before={"README.md": was}))
    assert "install" in jobs(of("README.md")), "with no earlier text there is nothing to hold it to"


def test_a_moved_baseline_number_runs_the_project_of_its_file():
    path = "tests/coverage-baseline.json"
    now = json.loads((ROOT / path).read_text())
    key = next(name for name in now if name.startswith("plugins/worktree/"))
    chosen = of(path, before={path: json.dumps({**now, key: now[key] + 1})})
    assert chosen.python == {"plugins/worktree"}
    assert jobs(of("tests/size-baseline.json")) >= ALWAYS | {"size"}


def test_a_file_added_to_a_directory_that_is_walked_runs_the_walker():
    assert "bridge" not in of("plugins/worktree/worktree/ship.py").python
    assert "bridge" in of("plugins/worktree/worktree/new.py", listed=True).python, "the bridge walks plugins/"


def test_a_split_suite_is_a_job_to_each_part_and_one_that_adds_them_up():
    jobs_of = select_checks.python_jobs(ROOT, {"lab", "bridge"})
    assert [job["name"] for job in jobs_of] == ["bridge 1/2", "bridge 2/2", "lab"]
    assert [job["part"] for job in jobs_of] == ["1/2", "2/2", ""]
    assert of("bridge/tldrack/work_trees.py").run["coverage"]
    assert not of("plugins/worktree/worktree/ship.py").run["coverage"], "nothing to add up"


def test_a_removed_file_runs_the_suite_that_still_reads_it():
    """The new tree no longer tracks it, so a reader of that tree alone would call it nobody's dependency."""
    gone = "schemas/tests/fixtures/snapshot-keys.json"
    after = Tree(ROOT, TREE.files - {gone})
    chosen = select(after, [Change(gone, True)], {}.get)
    assert "bridge" in chosen.python and not chosen.everything
    assert select(after, [Change("docs/NEVER_READ.md", True)], {}.get).run == of("docs/TESTING.md").run


def test_a_project_that_is_gone_runs_everything():
    gone = "plugins/devices/pyproject.toml"
    assert "a project with it" in select(Tree(ROOT, TREE.files - {gone}), [Change(gone, True)], {}.get).everything


# ── The change, in a real repository ─────────────────────────────────────────────────────────────


def git(root: Path, *args: str) -> str:
    who = ("-c", "user.name=x", "-c", "user.email=x@example.com", "-c", "commit.gpgsign=false")
    return subprocess.run(["git", *who, *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def merged(tmp_path: Path) -> tuple[Path, str]:
    """A pull request's merge, as GitHub checks it out: `main` moved on after the branch left it."""
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "pyproject.toml").write_text("[project]\nname = 'a'\n")
    (tmp_path / "a" / "test_a.py").write_text("")
    (tmp_path / "a" / "moves.py").write_text("x = 1\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "base")
    git(tmp_path, "checkout", "-qb", "topic")
    git(tmp_path, "mv", "a/moves.py", "a/moved.py")
    git(tmp_path, "commit", "-qm", "topic")
    git(tmp_path, "checkout", "-q", "main")
    (tmp_path / "b.md").write_text("later on main\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "main moved")
    before = git(tmp_path, "rev-parse", "HEAD")
    git(tmp_path, "merge", "-q", "--no-ff", "-m", "merge", "topic")
    return tmp_path, before


def pull(head: str = "o/r") -> dict:
    return {"pull_request": {"head": {"repo": {"full_name": head}}}, "repository": {"full_name": "o/r"}}


def test_a_pull_request_and_its_merge_are_the_same_change(merged):
    root, before = merged
    assert changed(root, before) == [Change("a/moved.py", True), Change("a/moves.py", True)], "main's own commits are not in it"
    as_pull = for_event(Tree(root), pull())
    as_push = for_event(Tree(root), {"before": before, "repository": {"full_name": "o/r"}})
    assert not as_pull.everything and as_pull == as_push and as_pull.python == {"a"}


@pytest.mark.parametrize(
    ("event", "why"),
    [
        (pull("someone/r"), "from a fork"),
        ({"pull_request": {"head": {"repo": None}}, "repository": {"full_name": "o/r"}}, "from a fork"),
        ({"before": "0" * 40}, "no earlier commit"),
        ({"before": "f" * 40}, "no earlier commit"),
        ({}, "no earlier commit"),
    ],
    ids=["fork", "deleted-fork", "new-branch", "forced-push", "no-event"],
)
def test_a_fork_and_a_change_that_cannot_be_read_run_everything(merged, event, why):
    chosen = for_event(Tree(merged[0]), event)
    assert why in chosen.everything and all(chosen.run.values())


# ── The verdict ──────────────────────────────────────────────────────────────────────────────────


def run_of(**results: str) -> dict:
    """`ci-ok`'s needs for a documentation change that a suite reads, all as they should be but for `results`."""
    ended = dict.fromkeys(select_checks.JOBS, "skipped")
    ended |= {"select": "success", "purity": "success", "lint": "success", "python": "success"}
    return {job: {"result": result} for job, result in {**ended, **{k.replace("_", "-"): v for k, v in results.items()}}.items()}


CHOSEN = {job: job in {"purity", "lint", "python"} for job in select_checks.JOBS}


def test_a_job_left_out_on_purpose_passes():
    assert verdict(run_of(), CHOSEN) == []


@pytest.mark.parametrize(
    ("results", "message"),
    [
        ({"python": "failure"}, "python was chosen and ended `failure`"),
        ({"python": "skipped"}, "python was chosen and ended `skipped`"),
        ({"python": "cancelled"}, "python was chosen and ended `cancelled`"),
        ({"lint": "skipped"}, "lint was chosen and ended `skipped`"),
        ({"journeys": "success"}, "journeys was left out and ended `success`"),
        ({"select": "failure"}, "the selection did not succeed"),
        ({"newcomer": "success"}, "newcomer is no job the selection knows"),
    ],
)
def test_every_way_a_run_can_miss_what_was_chosen_fails(results, message):
    assert [message in line for line in verdict(run_of(**results), CHOSEN)] == [True]


def test_a_run_without_a_selection_or_without_a_chosen_job_fails():
    assert verdict(run_of(), None)
    needs = run_of()
    del needs["python"]
    assert verdict(needs, CHOSEN) == ["python was chosen and is not a job of this run"]


def test_the_summary_says_why_for_every_job():
    text = summary(of("plugins/worktree/worktree/ship.py"))
    assert "| python (plugins/worktree) | yes | `plugins/worktree/worktree/ship.py` |" in text
    assert "| journeys | no | no changed file needs it |" in text
    assert text.count("\n| ") == len(select_checks.JOBS) + 1
