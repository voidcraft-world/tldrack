"""Which repository a problem is about (`tldrack/fixes/repository.py`): only what its reports say, and None for the rest. The
repositories are directories in `tmp_path` with git's own files, and no git runs."""

from __future__ import annotations

import shutil
import time

import pytest

from tldrack.findings import FindingSighting
from tldrack.fixes.repository import _PATH_RE, repository_at, suggested

BOX, TIDE = "recipe-box-0123abcd", "tide-table-4567cdef"
ITS_PULL = "https://github.com/sample-org/tide-table/pull/690"
SESSIONS = {"box": "recipe-box", "tide": "tide-table", "tree": "trees/recipe-box/one", "map": "garden-map", "notes": "notes"}


@pytest.fixture
def served(tmp_path) -> dict[str, dict]:
    """Two served repositories, a worktree of the first, one repository that is not served, and a directory in none."""
    for name in ("recipe-box", "tide-table", "garden-map"):
        (tmp_path / name / ".git" / "worktrees").mkdir(parents=True)
        (tmp_path / name / "README.md").touch()
    for path in ("recipe-box/src/oven.py", "tide-table/src/moon.py", "garden-map/src/bed.py"):
        (tmp_path / path).parent.mkdir()
        (tmp_path / path).touch()
    for name in ("recipe-box", "tide-table"):
        (tmp_path / name / "src" / "both.py").touch()
    private = tmp_path / "recipe-box" / ".git" / "worktrees" / "one"
    private.mkdir()
    (private / "commondir").write_text("../..\n")
    tree = tmp_path / "trees" / "recipe-box" / "one"
    tree.mkdir(parents=True)
    (tree / ".git").write_text(f"gitdir: {private}\n")
    (tmp_path / "notes").mkdir()
    return {
        key: {"key": key, "path": str(tmp_path / name), "worktree_root": str(tmp_path / "trees" / name)}
        for key, name in ((BOX, "recipe-box"), (TIDE, "tide-table"))
    }


def said(text: str = "It is slow", session: str = "gone", run: str | None = None, **more) -> FindingSighting:
    report = {"description": text, "impact": None, "evidence": [{"text": "seen"}], "next_check": None}
    source = {"lineage": session, "session": session}
    return FindingSighting(
        "f-000000000001", 1.0, {**report, "source": source, "run": {"id": run, "step": "S1"} if run else None, **more}
    )


@pytest.fixture
def about(served, tmp_path):
    directories = {name: str(tmp_path / path) for name, path in SESSIONS.items()}
    runs = {"R0101-0a0a": TIDE, "R0101-0b0b": "garden-map-89ab0123"}
    pulls = {ITS_PULL: TIDE}
    return lambda *reports: suggested(reports, served, directories, runs.get, pulls.get)


@pytest.mark.parametrize(
    ("reports", "repository"),
    [
        ([said(session="box")], BOX),
        ([said(session="box"), said(session="tree")], BOX),
        ([said(session="box"), said(session="tide")], None),
        ([said(session="map")], None),
        ([said(session="box"), said(session="map")], None),
        ([said(session="box", run="R0101-0a0a")], TIDE),
        ([said(session="box", run="R0101-0b0b")], None),
        ([said(session="box", run="R0101-0c0c")], BOX),
        ([said(session="gone", pull=ITS_PULL)], TIDE),
        ([said(session="box", run="R0101-0c0c", pull=ITS_PULL)], TIDE),
        ([said(session="box", pull=f"{ITS_PULL}1")], BOX),
        ([said(session="box"), said(session="box", pull=ITS_PULL)], None),
        ([said(session="gone")], None),
        ([said(session="notes")], None),
        ([], None),
    ],
    ids=[
        "its session",
        "a worktree of the same",
        "two repositories",
        "one that is not served",
        "one served and one not",
        "its run, whatever the session does now",
        "a run of one that is not served",
        "a run that nobody knows",
        "its pull request, with its session gone",
        "its pull request, wherever its session worked",
        "a pull request of no served repository",
        "a pull request of another one than a session",
        "nobody knows",
        "in no repository",
        "no report",
    ],
)
def test_where_the_reports_came_from(about, reports, repository):
    assert about(*reports) == repository


@pytest.mark.parametrize(
    ("reports", "repository"),
    [
        ([said("src/oven.py is slow")], BOX),
        ([said("See `src/oven.py:12`, and (README.md).")], BOX),
        ([said("x", next_check="Run src/moon.py"), said("x", evidence=[{"text": "src/both.py"}])], TIDE),
        ([said("src/both.py is slow")], None),
        ([said("src/oven.py and src/moon.py")], None),
        ([said("src/oven.py and src/gone.py")], None),
        ([said("src/bed.py")], None),
        ([said("See https://example.org/src/oven.py")], None),
        ([said("src/../src/oven.py")], None),
        ([said("README.md is old")], None),
        ([said("src/oven.py", session="tide"), said("It is slow")], None),
        ([said("src/moon.py", session="tide"), said("It is slow")], TIDE),
        ([said("src/moon.py", session="box")], BOX),
        ([said("src/moon.py", session="map"), said("It is slow")], None),
    ],
    ids=[
        "a path that one has",
        "with a line and quotes",
        "every text is read",
        "a path that two have",
        "two paths of two",
        "one path that none has",
        "a path of one that is not served",
        "a link is no path",
        "nothing climbs",
        "a bare name is in every repository",
        "the paths and a known report disagree",
        "and agree",
        "known reports need no path",
        "a known one elsewhere",
    ],
)
def test_the_paths_are_asked_when_a_report_came_from_nobody_knows_where(about, reports, repository):
    assert about(*reports) == repository


def test_a_whole_path_counts_only_inside_its_repository(about, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert about(said(f"{tmp_path}/recipe-box/src/oven.py is slow")) == BOX
    assert about(said("~/trees/recipe-box/one/.git and ~/recipe-box/src/oven.py")) == BOX
    assert about(said("~/garden-map/src/bed.py is slow")) is None
    assert about(said("/etc/hosts.conf and src/oven.py")) is None


def test_a_removed_worktree_is_still_its_repositorys(served, tmp_path):
    shutil.rmtree(tmp_path / "trees" / "recipe-box" / "one")
    assert repository_at(str(tmp_path / "trees" / "recipe-box" / "one"), served) == BOX
    assert repository_at(str(tmp_path / "trees" / "recipe-box-old" / "one"), served) is None
    del served[TIDE]["worktree_root"]  # a plugin from before the root was said
    assert repository_at(str(tmp_path / "tide-table" / "gone"), served) == TIDE


@pytest.mark.parametrize("text", ["a/" * 20_000, "a." * 20_000, "/" * 40_000, "~" * 40_000, "a/b." * 10_000 + "!"])
def test_no_text_makes_the_search_slow(text):
    began = time.monotonic()
    _PATH_RE.findall(text)
    assert time.monotonic() - began < 1
