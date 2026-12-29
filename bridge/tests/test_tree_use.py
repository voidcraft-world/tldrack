"""tree_use.py: who is in a worktree, when an agent last worked there, and whether an open LEAD run needs its branch."""

import json
import os

import pytest

from tldrack import main as main_module
from tldrack.icons import SessionIconStore
from tldrack.lead.runs import branch_for
from tldrack.main import ShutdownControl, StatusStore, build_status_handler
from tldrack.models import SessionModelStore
from tldrack.tree_use import SIGHTING_SECONDS, Known, Lane, TreeUse, lead_lanes, newest_transcripts, transcript_folder, uses

NOW = 1_000_000.0
NOBODY = {"sessions": [], "last_active_at": None, "lead": None, "lead_closed_at": None}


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
    assert used(trees) == dict.fromkeys(("door", "door-bell", "lamp"), NOBODY)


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
    assert found["door"] == {**NOBODY, "last_active_at": NOW - 300}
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


def step(branch, state="closed", merged=True, **fields):
    record = {"pr": 7, "head": "a" * 40, "at": NOW - 90} if merged else None
    return {"branch": branch, "state": state, "kind": "change", "closed_at": NOW - 80, "merged": record, **fields}


@pytest.mark.parametrize(
    ("steps", "closed_at"),
    [
        ([step("feat/door")], NOW - 80),
        ([step("feat/door", merged=False)], None),
        ([step("feat/door", state="reopened")], None),
        ([step("feat/door", kind="report")], None),
        ([step("feat/door", closed_at=None)], None),
        ([step("feat/door"), step("feat/door", state="working")], None),
        ([step("feat/door"), step("feat/door", closed_at=NOW - 10)], NOW - 10),
    ],
    ids=["closed and merged", "no merge proof", "reopened", "a report", "no time", "a second step works on it", "two closed"],
)
def test_a_run_says_when_the_step_of_a_branch_was_finished(trees, steps, closed_at):
    lanes = lead_lanes([{"id": "R7", "repo": "shop", "base": "main"}], lambda _run: steps)
    found = used(trees, lanes=lanes)["door"]
    assert (found["lead"], found["lead_closed_at"]) == ("R7", closed_at)


def test_a_finished_step_never_frees_the_runs_base_or_a_branch_no_step_names():
    steps = {"R7": [step(branch_for("R7", "s1")), step("feat/base")], "R8": []}
    runs = [{"id": "R7", "repo": "shop", "base": "feat/base"}, {"id": "R8", "repo": "shop", "base": branch_for("R7", "s1")}]
    tree = [{"path": f"/none/{n}", "branch": b, "session": None} for n, b in enumerate(("feat/base", branch_for("R7", "s1-fix")))]
    found = uses("shop", tree, Known(rows=[], lanes=lead_lanes(runs[:1], steps.__getitem__)), NOW)
    assert [(use["lead"], use["lead_closed_at"]) for use in found.values()] == [("R7", None)] * 2
    own = [{"path": "/none/s1", "branch": branch_for("R7", "s1"), "session": None}]
    alone, shared = (uses("shop", own, Known(rows=[], lanes=lead_lanes(r, steps.__getitem__)), NOW) for r in (runs[:1], runs))
    assert alone["/none/s1"]["lead_closed_at"] == NOW - 80 and shared["/none/s1"]["lead_closed_at"] is None


def said(stamp, *names):
    return json.dumps({"timestamp": stamp, "text": " ".join(f"cd ~/trees/{name}/src" for name in names)})


def test_a_live_session_that_names_a_finished_tree_dates_it(tmp_path):
    root = tmp_path.resolve() / "trees"
    names = ["door", "door-bell", *(f"t{n}" for n in range(8))]
    made = [{"path": str(root / name), "branch": f"feat/{name}", "session": None} for name in names]
    talk = tmp_path / "talk.jsonl"
    listing = said("1970-01-12T13:40:00.000Z", *names)
    talk.write_text("\n".join([said("1970-01-12T13:30:00.123Z", "door"), said("1970-01-12T13:00:00Z", "door"), listing, "{cut"]))
    closed = [Lane("shop", tree["branch"], "R7", closed_at=NOW - 80) for tree in made if tree["branch"] != "feat/t0"]
    found = uses("shop", made, Known(rows=[], lanes=closed, talking=[str(talk)]), NOW)
    at = {os.path.basename(path): use["last_active_at"] for path, use in found.items()}
    # Named by its whole name, at the newest line that is no listing of every tree.
    assert at["door"] == 999_000 and set(at.values()) == {999_000, None} and at["door-bell"] is None


def test_a_transcript_nobody_can_read_is_not_silence(trees):
    gone = Known(rows=[], lanes=[Lane("shop", "feat/door", "R7", closed_at=NOW - 80)], talking=["/none/talk.jsonl"])
    with pytest.raises(OSError):
        uses("shop", trees, gone, NOW)
    assert uses("shop", trees, Known(rows=[], talking=["/none/talk.jsonl"]), NOW)  # no finished tree: nothing is read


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


class TestWhereSessionsWereSeen:
    @pytest.fixture
    def seen(self, trees):
        now = [NOW]
        use = TreeUse(wall=lambda: now[0])
        return use, now, [tree["path"] for tree in trees]

    def test_nobody_knows_before_the_first_snapshot_or_long_after_the_last(self, seen):
        use, now, (door, *rest) = seen
        assert use.seen_live([door, *rest]) is None
        use.saw([row(cwd=door)])
        now[0] += SIGHTING_SECONDS
        assert use.seen_live([door, *rest]) == {door: NOW}
        now[0] += 1
        assert use.seen_live([door, *rest]) is None

    def test_a_place_outlives_its_session(self, seen):
        use, now, (door, bell, lamp) = seen
        use.saw([row(cwd=door + "/src"), row(session="b", cwd="/", work_tree={"path": bell})])
        now[0] += 5
        use.saw([row(cwd="/elsewhere")])
        assert use.seen_live([door, bell, lamp]) == {door: NOW, bell: NOW}

    @pytest.mark.parametrize("rows", [[], [row(live=False, cwd="/")]], ids=["no session listed", "none live"])
    def test_a_listing_with_no_live_session_says_nothing(self, seen, rows):
        use, now, (door, *_rest) = seen
        use.saw(rows)
        assert use.seen_live([door]) is None

    def test_a_link_and_a_tree_inside_a_tree(self, seen, tmp_path):
        use, _now, (door, _bell, lamp) = seen
        inner = door + "/.claude/worktrees/in"
        os.makedirs(inner)
        os.symlink(lamp, tmp_path / "link")
        use.saw([row(cwd=inner + "/src"), row(cwd=str(tmp_path / "link"))])
        assert use.seen_live([door, inner, lamp]) == {inner: NOW, lamp: NOW}

    def test_every_snapshot_the_bridge_builds_says_where_its_sessions_are(self, trees, tmp_path, monkeypatch):
        listed = {"vc-1": {"title": None, "attached": False, "cwd": trees[0]["path"], "profile": None}}
        monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: dict(listed))
        monkeypatch.setattr(main_module, "list_tmux_clients", dict)
        use = TreeUse()
        handler = build_status_handler(
            store=StatusStore(),
            icon_store=SessionIconStore(tmp_path / "icons.json"),
            model_store=SessionModelStore(tmp_path / "models.json"),
            default_session="tldrack",
            bridge_info={"pid": 1234, "started_at": 0.0},
            control=ShutdownControl("status-only"),
            tree_use=use,
        )
        paths = [tree["path"] for tree in trees]
        assert use.seen_live(paths) is None
        object.__new__(handler).snapshot_payload()
        seen = use.seen_live(paths)
        assert seen is not None and set(seen) == {trees[0]["path"]}
