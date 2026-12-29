"""tree_use.py: who is in a worktree, when an agent last worked there, and whether an open LEAD run needs its branch."""

import os

import pytest

from tldrack.lead.runs import branch_for
from tldrack.tree_use import Known, Lane, TreeUse, lead_lanes, newest_transcripts, transcript_folder, uses

NOW = 1_000_000.0


@pytest.fixture
def trees(tmp_path):
    root = tmp_path.resolve()
    made = [
        {"path": str(root / name), "branch": f"feat/{name}", "session": f"wt-feat-{name}"}
        for name in ("door", "door-bell", "lamp")
    ]
    for tree in made:
        os.mkdir(tree["path"])
    return made


def row(**fields):
    return {"session": "work", "live": True, "state": "free", "age_seconds": 60, **fields}


def used(trees, **known):
    found = uses("shop", trees, Known(**{"rows": [], **known}), NOW)
    return {os.path.basename(path): use for path, use in found.items()}


def test_a_tree_nobody_touched_is_still_answered_for(trees):
    assert used(trees) == {name: {"sessions": [], "last_active_at": None, "lead": None} for name in ("door", "door-bell", "lamp")}


@pytest.mark.parametrize(
    ("place", "inside"),
    [
        (lambda t: {"cwd": t["path"]}, True),
        (lambda t: {"cwd": t["path"] + "/src/deep"}, True),
        (lambda t: {"cwd": "/", "work_tree": {"path": t["path"]}}, False),
        (lambda t: {"cwd": "/", "session": t["session"]}, False),
    ],
    ids=["its directory", "below it", "its tools act there", "its name"],
)
def test_a_live_session_is_in_the_tree_by_any_one_witness(trees, place, inside):
    found = used(trees, rows=[row(**place(trees[0]), state="working", attached=1)])
    (session,) = found["door"]["sessions"]
    assert (session["state"], session["attached"], session["exited"], session["inside"]) == ("working", True, False, inside)
    assert found["door"]["last_active_at"] == NOW - 60
    assert found["door-bell"]["sessions"] == [] == found["lamp"]["sessions"]


def test_a_longer_name_is_another_tree(trees):
    found = used(trees, rows=[row(cwd=trees[1]["path"])])
    assert found["door"]["sessions"] == [] and len(found["door-bell"]["sessions"]) == 1


def test_a_link_to_the_tree_is_the_tree(trees, tmp_path):
    os.symlink(trees[2]["path"], tmp_path / "link")
    assert len(used(trees, rows=[row(cwd=str(tmp_path / "link"))])["lamp"]["sessions"]) == 1


def test_a_session_that_never_reported_was_active_when_it_started(trees):
    found = used(trees, rows=[row(cwd=trees[0]["path"], age_seconds=None, created_at=NOW - 500)])
    assert found["door"]["last_active_at"] == NOW - 500


def test_a_session_that_is_gone_dates_the_tree_and_is_not_in_it(trees):
    dead = row(cwd=trees[0]["path"], live=False, age_seconds=900)
    found = used(trees, rows=[dead], left=[("old", trees[0]["path"], NOW - 300), ("wt-feat-lamp", None, NOW - 40)])
    assert found["door"] == {"sessions": [], "last_active_at": NOW - 300, "lead": None}
    assert found["lamp"]["last_active_at"] == NOW - 40


def test_transcripts_date_the_tree_with_the_longest_name_they_could_belong_to(trees):
    written = [(transcript_folder(trees[1]["path"]), NOW - 20), (transcript_folder(trees[0]["path"] + "/src"), NOW - 70)]
    found = used(trees, transcripts=written)
    assert found["door-bell"]["last_active_at"] == NOW - 20
    assert found["door"]["last_active_at"] == NOW - 70


def test_the_newest_transcript_of_every_account_is_read_and_a_missing_root_is_not_an_error(tmp_path):
    folder = tmp_path / "account" / "projects" / "-srv-door"
    folder.mkdir(parents=True)
    (tmp_path / "account" / "projects" / "-srv-empty").mkdir()
    for name, at in (("a.jsonl", 100), ("b.jsonl", 200), ("notes.txt", 900)):
        (folder / name).write_text("")
        os.utime(folder / name, (at, at))
    assert newest_transcripts([str(tmp_path / "nobody"), str(tmp_path / "account")]) == ([("-srv-door", 200)], [])


def test_a_folder_the_trees_share_dates_only_the_tree_each_transcript_worked_in(trees, tmp_path):
    """One shared folder used to make every tree as fresh as the busiest agent in the repository."""
    projects = tmp_path / "account" / "projects"
    shared = projects / "-srv-main"
    shared.mkdir(parents=True)
    for tree in trees:
        (projects / transcript_folder(tree["path"])).symlink_to(shared)
    line = '{"type":"user","cwd":"%s"}\n'
    filler = '{"type":"assistant"}\n' * 8000
    for name, text, at in (
        ("a.jsonl", line % "/srv/main", NOW - 5),
        ("b.jsonl", line % "/srv/main" + filler + line % (trees[0]["path"] + "/src"), NOW - 900),
        ("c.jsonl", '{"cwd": broken', NOW - 1),
    ):
        (shared / name).write_text(text)
        os.utime(shared / name, (at, at))
    folders, worked = newest_transcripts([str(tmp_path / "account")])
    found = used(trees, transcripts=folders, worked=worked)
    assert {name: use["last_active_at"] for name, use in found.items()} == {"door": NOW - 900, "door-bell": None, "lamp": None}


def test_an_open_run_holds_its_own_branches_its_steps_and_its_base():
    steps = {"R7": [{"branch": "fix/by-hand"}, {"branch": None}]}
    lanes = lead_lanes([{"id": "R7", "repo": "shop", "title": "Doors", "base": "feat/base"}], steps.__getitem__)

    def holder(branch, repo="shop"):
        return next((lane.run for lane in lanes if lane.holds(repo, branch)), None)

    assert {holder(branch_for("R7", "s1")), holder("fix/by-hand"), holder("feat/base")} == {"R7 (Doors)"}
    assert holder(branch_for("R70", "s1")) is None and holder("feat/other") is None and holder(None) is None
    assert holder("fix/by-hand", repo="attic") is None


def test_a_run_with_no_repository_named_holds_the_branch_in_any(trees):
    assert used(trees, lanes=[Lane(None, "feat/door", "R1")])["door"]["lead"] == "R1"


def test_not_bound_is_not_known_and_an_error_is_not_an_answer(trees):
    asked = TreeUse()
    assert asked("shop", trees) is None
    asked.bind(lambda: Known(rows=[row(cwd=trees[0]["path"])]))
    assert len(asked("shop", trees)[trees[0]["path"]]["sessions"]) == 1

    def broken():
        raise OSError("the store is gone")

    asked.bind(broken)
    with pytest.raises(OSError):
        asked("shop", trees)
