"""The plan mirror: the store, its routes over real HTTP, and the CLI pushing to a real handler.

No tmux runs: `live` stands in for the tmux listing, so a session has the lineage a test gives it.
"""

from __future__ import annotations

import copy
import json
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from click.testing import CliRunner

from tldrack import main as main_module
from tldrack import mission_cli, plan_cli, plan_doc, plan_page
from tldrack import plans as plans_module
from tldrack.icons import SessionIconStore
from tldrack.main import ShutdownControl, StatusStore, build_status_handler
from tldrack.models import SessionModelStore
from tldrack.plan_doc import PlanError
from tldrack.plans import INDEX_COPY, MAX_PAGE_BYTES, PAGE_POLICY, PlanStore, plan_key
from tldrack.snapshot import PaneSessionCache

VECTORS = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/plan-vectors.json").read_text(encoding="utf-8")
)
L1, L2 = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"


def base() -> dict:
    return copy.deepcopy(VECTORS["base"])


class Clock:
    def __init__(self) -> None:
        self.now = 1_764_300_000.0

    def __call__(self) -> float:
        self.now += 1
        return self.now


def restored(file: Path, name: str, value: object) -> None:
    """The stored plan with `name` as `value` says: gone when that is "absent"."""
    raw = json.loads(file.read_text(encoding="utf-8"))
    raw[name] = value
    if value == "absent":
        del raw[name]
    file.write_text(json.dumps(raw), encoding="utf-8")


# ── the store ───────────────────────────────────────────────────────────────


def test_a_push_is_kept_with_its_view_and_survives_a_restart(tmp_path):
    store = PlanStore(tmp_path / "plans", clock=Clock())
    row = store.put("/work/app/docs/plan.html", base(), "<html>page</html>", L1)
    assert row["key"] == plan_key("/work/app/docs/plan.html") and row["has_page"] and row["followers"] == [L1]
    assert row["view"]["wave"] == {"1.1": 1, "1.2": 2, "2.1": 2, "2.2": 3}
    assert row["view"]["status"]["2.1"] == "ready" and row["view"]["progress"]["owed"] == 4
    again = PlanStore(tmp_path / "plans", clock=Clock())
    assert again.view()["plans"] == [row] and again.page(row["key"]) == "<html>page</html>"


def test_a_plan_belongs_to_its_main_checkout_from_a_worktree_too_even_once_the_tree_is_gone(tmp_path):
    main = tmp_path / "app"
    private = main / ".git" / "worktrees" / "feat"
    private.mkdir(parents=True)
    (private / "commondir").write_text("../..\n", encoding="utf-8")
    (private / "HEAD").write_text("ref: refs/heads/feat\n", encoding="utf-8")
    tree = tmp_path / "trees" / "feat"
    tree.mkdir(parents=True)
    (tree / ".git").write_text(f"gitdir: {private}\n", encoding="utf-8")
    store = PlanStore(tmp_path / "plans", clock=Clock())
    assert store.put(str(main / "docs/plans/a.html"), base())["directory"] == str(main)
    in_tree = store.put(str(tree / "docs/plans/b.html"), base())
    assert in_tree["directory"] == str(main)
    assert store.put(str(tmp_path / "loose/c.html"), base())["directory"] == str(tmp_path / "loose")
    (tree / ".git").unlink()
    assert PlanStore(tmp_path / "plans").get(in_tree["key"])["directory"] == str(main)


@pytest.mark.parametrize("stored", ["absent", "", 7])
def test_a_stored_plan_with_no_directory_or_a_bad_one_works_it_out_on_load(tmp_path, stored):
    (tmp_path / "app/.git").mkdir(parents=True)
    key = PlanStore(tmp_path / "plans").put(str(tmp_path / "app/docs/plan.html"), base())["key"]
    restored(tmp_path / "plans" / f"{key}.json", "directory", stored)
    assert PlanStore(tmp_path / "plans").get(key)["directory"] == str(tmp_path / "app")


def test_the_newest_push_is_first_and_replaces_the_plan_not_the_followers(tmp_path):
    store = PlanStore(tmp_path / "plans", clock=Clock())
    store.put("/a/plan.html", base(), None, L1)
    store.put("/b/plan.html", base(), None, L2)
    moved = base()
    plan_doc.mark_done(moved, "1.2", "PR #2", "2026-11-22")
    store.put("/a/plan.html", moved, None, None)
    plans = store.view()["plans"]
    assert [row["path"] for row in plans] == ["/a/plan.html", "/b/plan.html"]
    assert plans[0]["plan"]["steps"][1]["state"] == "done" and plans[0]["followers"] == [L1]
    assert plans[0]["has_page"] is False


def test_a_session_follows_the_plan_it_last_pushed(tmp_path):
    store = PlanStore(tmp_path / "plans", clock=Clock())
    store.put("/a/plan.html", base(), None, L1)
    store.put("/b/plan.html", base(), None, L1)
    assert store.plan_of_follower(L1)["path"] == "/b/plan.html"
    assert store.get(plan_key("/a/plan.html"))["followers"] == []
    store.put("/b/plan.html", base(), None, "wt-a-name-is-not-a-lineage")
    assert store.get(plan_key("/b/plan.html"))["followers"] == [L1]
    assert store.plan_of_follower(L2) is None and store.plan_of_follower(None) is None


def test_a_session_runs_a_plan_while_it_follows_it_and_holds_a_step(tmp_path):
    store = PlanStore(tmp_path / "plans", clock=Clock())
    plan = base()
    step = plan_doc.ready_steps(plan)[0]
    store.put("/a/plan.html", plan, None, L1)
    assert (L1, "vc-1") not in store.running(), "writing a plan is not running it"

    plan_doc.claim(plan, step["id"], "vc-1", "2026-11-22T10:00:00Z")
    store.put("/a/plan.html", plan, None, L1)
    count = plan_doc.progress(plan)
    held = {
        "done": count["done"],
        "total": count["owed"],
        "current": f"{step['id']} {step['title']}"[:80],
        "title": plan["title"][:80],
    }
    assert store.running()[L1, "vc-1"] == held
    assert not any(name == "vc-1" for lineage, name in store.running() if lineage != L1)

    key = plan_key("/a/plan.html")
    store.set_completed(key, True)
    assert store.running() == {}, "the operator called it complete"
    store.set_completed(key, False)
    plan_doc.mark_done(plan, step["id"], "PR #1", "2026-11-22")
    store.put("/a/plan.html", plan, None, L1)
    assert (L1, "vc-1") not in store.running()


def test_a_path_means_its_plan_or_the_plan_imported_from_it(tmp_path):
    store = PlanStore(tmp_path / "plans", clock=Clock())
    imported = base()
    imported["imported_from"] = "/work/app/docs/old.md"
    store.put("/work/app/docs/new.html", imported, None)
    assert store.plan_for_path("/work/app/docs/new.html")["path"] == "/work/app/docs/new.html"
    assert store.plan_for_path("/work/app/docs/old.md")["path"] == "/work/app/docs/new.html"
    assert store.plan_for_path("/work/app/docs/other.md") is None and store.plan_for_path(None) is None


def test_every_plan_a_path_can_mean_is_told_apart_from_the_one_that_is_taken(tmp_path):
    store = PlanStore(tmp_path / "plans", clock=Clock())
    old = "/work/app/docs/old.md"
    for name in ("a", "b"):
        store.put(f"/work/app/docs/{name}.html", {**base(), "imported_from": old}, None)
    assert [row["path"] for row in store.plans_for_path(old)] == ["/work/app/docs/b.html", "/work/app/docs/a.html"]
    assert store.plan_for_path(old)["key"] == store.plans_for_path(old)[0]["key"]
    store.put(old, base(), None)
    assert [row["path"] for row in store.plans_for_path(old)] == [old]
    assert store.plans_for_path("/work/app/docs/other.md") == store.plans_for_path(None) == []


@pytest.mark.parametrize(
    "path, plan, page, why",
    [
        ("docs/plan.html", "base", None, "absolute path"),
        (7, "base", None, "absolute path"),
        ("/a/plan.html", {"format": "nope"}, None, "not a valid plan"),
        ("/a/plan.html", "base", 7, "page must be text"),
        ("/a/plan.html", "base", "x" * (MAX_PAGE_BYTES + 1), "page must be text"),
    ],
)
def test_a_bad_push_is_refused_and_changes_nothing(tmp_path, path, plan, page, why):
    store = PlanStore(tmp_path / "plans", clock=Clock())
    with pytest.raises(PlanError, match=why):
        store.put(path, base() if plan == "base" else plan, page)
    assert store.view() == {"plans": []}


def test_no_number_of_plans_pushes_one_out(tmp_path):
    """There was a limit of 200, and the plan past it took the oldest with it, mark and page."""
    store = PlanStore(tmp_path / "plans", clock=Clock())
    first = store.put("/work/0/plan.html", base(), "<p>first</p>", L1)["key"]
    store.set_completed(first, True)
    for number in range(1, 260):
        store.put(f"/work/{number}/plan.html", base())
    for held in (store, PlanStore(tmp_path / "plans")):
        assert [row["path"] for row in listed(held)["plans"]] == [f"/work/{number}/plan.html" for number in reversed(range(260))]
        assert len(held.view()["plans"]) == len(held.answer()["plans"]) == 260
        assert held.get(first)["completed_at"] and held.get(first)["followers"] == [L1] and held.page(first) == "<p>first</p>"


def test_the_operators_mark_outlives_a_push_and_a_restart_and_ticks_no_step(tmp_path):
    clock = Clock()
    store = PlanStore(tmp_path / "plans", clock=clock)
    key = store.put("/a/plan.html", base(), "<p>page</p>")["key"]
    before = store.get(key)
    assert before["completed_at"] is None
    marked = store.set_completed(key, True)
    assert marked["completed_at"] is not None
    assert {**marked, "completed_at": None} == before
    assert store.set_completed(key, True)["completed_at"] == marked["completed_at"]  # the state asked for, never a toggle
    assert store.put("/a/plan.html", base(), None)["completed_at"] == marked["completed_at"]
    again = PlanStore(tmp_path / "plans")
    assert again.get(key)["completed_at"] == marked["completed_at"]
    assert again.set_completed(key, False)["completed_at"] is None
    assert PlanStore(tmp_path / "plans").get(key)["completed_at"] is None
    for unknown in ("0" * 16, "../index", None):
        assert store.set_completed(unknown, True) is None


@pytest.mark.parametrize("stored", ["absent", "yesterday", True])
def test_a_stored_plan_with_no_mark_or_a_bad_one_reads_unmarked(tmp_path, stored):
    key = PlanStore(tmp_path / "plans").put("/a/plan.html", base())["key"]
    restored(tmp_path / "plans" / f"{key}.json", "completed_at", stored)
    assert PlanStore(tmp_path / "plans").get(key)["completed_at"] is None


def test_a_page_key_is_a_key_or_nothing(tmp_path):
    store = PlanStore(tmp_path / "plans", clock=Clock())
    store.put("/a/plan.html", base(), "<p>page</p>")
    for key in ("../index", "", None, "0" * 16, "zzzzzzzzzzzzzzzz"):
        assert store.page(key) is None


# ── on disk ─────────────────────────────────────────────────────────────────


@pytest.fixture
def wrote(monkeypatch):
    """The names of the files written since this was last cleared. `wrote.refuse` makes the disk refuse those it holds for."""

    class Wrote(list):
        refuse = staticmethod(lambda name: False)

    names = Wrote()
    real = plans_module.replace_file

    def write(path: Path, text: str) -> None:
        if names.refuse(path.name):
            raise OSError("no space left")
        real(path, text)
        names.append(path.name)

    monkeypatch.setattr(plans_module, "replace_file", write)
    return names


def content(store: PlanStore) -> dict[str, dict]:
    return {row["key"]: row for row in store.view()["plans"]}


def test_a_change_writes_the_plan_it_is_about_and_no_other(tmp_path, wrote):
    store = PlanStore(tmp_path / "plans", clock=Clock())
    keys = [store.put(f"/p/{n}.html", base(), None, L1 if n == 3 else None)["key"] for n in range(30)]
    assert wrote == [f"{key}.json" for key in keys]
    changes = [
        (lambda: store.put("/p/7.html", base()), [7]),
        (lambda: store.set_completed(keys[8], True), [8]),
        (lambda: store.set_completed(keys[8], True), []),
        (lambda: store.put("/p/9.html", base(), None, L1), [9, 3]),  # a follower that moves: where it went, then what it left
        (lambda: store.put("/p/9.html", base(), None, L1), [9]),
        (lambda: store.forget(keys[10]), []),
    ]
    for change, wanted in changes:
        wrote.clear()
        change()
        assert wrote == [f"{keys[n]}.json" for n in wanted]
    assert not (tmp_path / "plans" / f"{keys[10]}.json").exists()
    assert content(PlanStore(tmp_path / "plans")) == content(store)


def test_a_forgotten_plan_stays_gone_and_a_new_push_of_it_starts_afresh(tmp_path):
    store = PlanStore(tmp_path / "plans", clock=Clock())
    key = store.put("/a/p.html", base(), "<p>old</p>", L1)["key"]
    store.set_completed(key, True)
    assert (
        store.forget(key) and listed(PlanStore(tmp_path / "plans"))["plans"] == [] and list((tmp_path / "plans").iterdir()) == []
    )
    row = store.put("/a/p.html", base())
    assert (row["completed_at"], row["followers"], row["has_page"]) == (None, [], False)
    assert content(PlanStore(tmp_path / "plans")) == {key: row}


@pytest.mark.parametrize("broken", ["{nope", "", "7", "[" * 100_000, '{"version": 2}', "another plan's"])
def test_a_plan_file_it_cannot_read_drops_that_plan_alone_and_is_never_deleted(tmp_path, broken, capsys):
    root = tmp_path / "plans"
    store = PlanStore(root, clock=Clock())
    a, b, c = (store.put(f"/{name}/p.html", base())["key"] for name in "abc")
    text = (root / f"{a}.json").read_text() if broken == "another plan's" else broken
    (root / f"{b}.json").write_text(text)
    again = PlanStore(root, clock=Clock())
    assert set(content(again)) == {a, c} and f"{b}.json" in capsys.readouterr().err
    assert again.forget(b) is False
    again.set_completed(a, True)
    assert (root / f"{b}.json").read_text() == text
    for n in (1, 2):
        again.put("/b/p.html", base())
        assert (root / f"{b}.unreadable.{n}.json").read_text() == text, "a push sets it aside"
        assert set(content(again)) == set(content(PlanStore(root))) == {a, b, c}
        (root / f"{b}.json").write_text(text)
        again = PlanStore(root, clock=Clock())


def test_a_write_that_the_disk_refused_is_made_by_the_next_change_of_any_plan(two, tmp_path, wrote, capsys):
    store, a, b = two
    wrote.refuse = lambda name: True
    store.set_completed(a, True)
    c = store.put("/c/p.html", base(), None, L1)["key"]
    assert store.get(a)["completed_at"] and store.get(c)["followers"] == [L1] and "could not persist" in capsys.readouterr().err
    old = content(PlanStore(tmp_path / "plans"))
    assert set(old) == {a, b} and old[a]["completed_at"] is None and old[a]["followers"] == [L1], "the disk is as it was"
    wrote.refuse = lambda name: name == f"{c}.json"
    store.put("/b/p.html", base())
    assert content(PlanStore(tmp_path / "plans"))[a]["followers"] == [L1], "it left /a only once /c is there"
    wrote.refuse = lambda name: False
    store.put("/b/p.html", base())
    assert content(PlanStore(tmp_path / "plans")) == content(store)


def test_a_plan_the_disk_would_not_drop_is_dropped_by_the_next_change(two, tmp_path, monkeypatch):
    store, a, b = two
    real = Path.unlink

    def refuse(path: Path, missing_ok: bool = False) -> None:
        raise OSError("read-only")

    monkeypatch.setattr(Path, "unlink", refuse)
    assert store.forget(a) and set(content(store)) == {b}
    monkeypatch.setattr(Path, "unlink", real)
    store.set_completed(b, True)
    assert set(content(PlanStore(tmp_path / "plans"))) == {b}


class Crash(BaseException):
    """The process is gone: nothing after it runs."""


def crash_at(monkeypatch, step: int, *, after: bool) -> None:
    """The process ends at write number `step`, before it lands or right after."""
    real, seen = plans_module.replace_file, iter(range(1000))

    def write(path: Path, text: str) -> None:
        dies = next(seen) == step
        if dies and not after:
            raise Crash
        real(path, text)
        if dies:
            raise Crash

    monkeypatch.setattr(plans_module, "replace_file", write)


@pytest.mark.parametrize("after", [False, True])
@pytest.mark.parametrize("step", [0, 1])
def test_a_crash_in_a_push_that_moves_a_follower_leaves_it_on_one_plan(two, tmp_path, monkeypatch, step, after):
    store, a, b = two
    before = content(store)
    with monkeypatch.context() as patch:
        crash_at(patch, step, after=after)
        with pytest.raises(Crash):
            store.put("/b/p.html", {**base(), "title": "New"}, None, L1)
    for _ in range(2):
        again = content(PlanStore(tmp_path / "plans"))
        if (step, after) == (0, False):
            assert again == before
        else:
            assert again[b]["plan"]["title"] == "New" and again[b]["followers"] == [L2, L1] and again[a]["followers"] == []


def test_writers_at_once_lose_nothing(tmp_path):
    """Each pushes its own plans, and all of them take the same follower from each other."""
    store = PlanStore(tmp_path / "plans")

    def work(name: int) -> None:
        for n in range(12):
            key = store.put(f"/{name}/{n}.html", {**base(), "title": f"{name} {n}"}, None, L1)["key"]
            store.set_completed(key, n % 2 == 0)
            if n % 3 == 0:
                store.forget(key)

    writers = [threading.Thread(target=work, args=(name,)) for name in range(4)]
    for writer in writers:
        writer.start()
    for writer in writers:
        writer.join()
    held = content(store)
    assert {row["path"] for row in held.values()} == {f"/{name}/{n}.html" for name in range(4) for n in range(12) if n % 3}
    assert sum(L1 in row["followers"] for row in held.values()) <= 1
    assert content(PlanStore(tmp_path / "plans")) == held and not store._owed


# ── from one index ──────────────────────────────────────────────────────────


COPY = f"{INDEX_COPY}.1.json"


def older(root: Path, rows: dict[str, dict]) -> str:
    """The store as an older bridge wrote it: `rows` by path, in one index."""
    root.mkdir(exist_ok=True)
    full = {"followers": [], "completed_at": None, "synced_at": 1.0, "directory": "/repo", "plan": base()}
    text = json.dumps({"version": 1, "plans": {plan_key(path): {"path": path, **full, **row} for path, row in rows.items()}})
    (root / "index.json").write_text(text, encoding="utf-8")
    return text


@pytest.fixture
def moving(tmp_path):
    root = tmp_path / "plans"
    rows = {f"/old/{n}.html": {"synced_at": float(n), "plan": {**base(), "title": f"Old {n}"}} for n in range(5)}
    rows["/old/1.html"] |= {"followers": [L1], "completed_at": 77.5, "directory": "/kept"}
    rows["/old/2.html"] |= {"followers": [L2]}
    text = older(root, rows)
    (root / f"{plan_key('/old/1.html')}.html").write_text("<p>one</p>")
    return root, text


def moved_whole(root: Path, text: str) -> None:
    store = PlanStore(root)
    assert [row["plan"]["title"] for row in store.view()["plans"]] == [f"Old {n}" for n in (4, 3, 2, 1, 0)]
    one, two = (store.get(plan_key(f"/old/{n}.html")) for n in (1, 2))
    assert (one["followers"], one["completed_at"], one["directory"], one["synced_at"]) == ([L1], 77.5, "/kept", 1.0)
    assert two["followers"] == [L2] and store.page(one["key"]) == "<p>one</p>" and one["has_page"]
    assert (root / "index.json").read_text() == (root / COPY).read_text() == text, "an older bridge lists what there was"
    assert len(list(root.glob(f"{INDEX_COPY}*"))) == 1


def test_an_older_store_is_moved_whole_and_once(moving, wrote):
    root, text = moving
    moved_whole(root, text)
    assert len(wrote) == 6 and wrote[-1] == COPY, "the copy says that the rest is there, so it is last"
    wrote.clear()
    moved_whole(root, text)
    assert wrote == []


@pytest.mark.parametrize("after", [False, True])
@pytest.mark.parametrize("step", range(6))
def test_a_crash_at_any_point_of_the_move_loses_nothing(moving, monkeypatch, step, after):
    root, text = moving
    with monkeypatch.context() as patch:
        crash_at(patch, step, after=after)
        with pytest.raises(Crash):
            PlanStore(root)
    assert (root / COPY).exists() is (step == 5 and after)
    moved_whole(root, text)


def test_a_disk_that_is_full_during_the_move_loses_nothing(moving, wrote):
    root, text = moving
    wrote.refuse = lambda name: len(wrote) >= 2
    store = PlanStore(root)
    assert len(content(store)) == 5 and not (root / COPY).exists()
    wrote.refuse = lambda name: False
    store.set_completed(plan_key("/old/0.html"), True)
    assert (root / COPY).read_text() == text and content(PlanStore(root)) == content(store)


def test_what_changed_since_the_move_is_not_taken_back_by_the_old_index(moving):
    root, _text = moving
    store = PlanStore(root)
    zero, one, two = (plan_key(f"/old/{n}.html") for n in range(3))
    store.forget(zero)
    store.set_completed(one, False)
    store.put("/old/2.html", {**base(), "title": "New"})
    held = content(store)
    assert zero not in held and content(PlanStore(root)) == held


def test_what_an_older_bridge_changed_after_a_rollback_is_taken_in_and_nothing_else(moving):
    root, _text = moving
    store = PlanStore(root)
    keys = [plan_key(f"/old/{n}.html") for n in range(5)]
    store.forget(keys[0])
    store.put("/old/3.html", {**base(), "title": "Newer here"})
    store.set_completed(keys[2], True)
    raw = json.loads((root / "index.json").read_text())
    rows = raw["plans"]
    rows[keys[1]] |= {"completed_at": None}  # reopened there
    rows[keys[2]] |= {"synced_at": 9e9, "plan": {**base(), "title": "Pushed there"}}
    rows[keys[3]] |= {"synced_at": 3.5}
    del rows[keys[4]]  # forgotten there, or pushed out by its limit: nobody can tell
    path = "/new/there.html"
    rows[plan_key(path)] = {**rows[keys[1]], "path": path, "synced_at": 9e9}
    (root / "index.json").write_text(json.dumps(raw))
    for _ in range(2):
        held = content(PlanStore(root))
        assert {row["plan"]["title"] for row in held.values()} == {"Old 1", "Pushed there", "Newer here", "Old 4"}
        assert set(held) == {*keys[1:], plan_key(path)}
        assert held[keys[1]]["completed_at"] is None and held[keys[2]]["completed_at"] is not None
    assert (root / f"{INDEX_COPY}.2.json").read_text() == (root / "index.json").read_text()
    assert (root / COPY).exists() and len(list(root.glob(f"{INDEX_COPY}*"))) == 2


def test_an_old_index_row_that_is_no_plan_stays_in_the_file_and_stops_no_other(tmp_path, capsys):
    root = tmp_path / "plans"
    text = older(root, {"/a.html": {}, "/b.html": {"plan": {"format": "nope"}}})
    assert [row["path"] for row in PlanStore(root).view()["plans"]] == ["/a.html"]
    assert "cannot read: 1." in capsys.readouterr().err and (root / "index.json").read_text() == (root / COPY).read_text() == text


@pytest.mark.parametrize("text", ["{nope", "[]", '{"plans": 7}'])
def test_an_old_index_it_cannot_read_is_left_as_it_is_and_the_store_works(tmp_path, text, capsys):
    root = tmp_path / "plans"
    root.mkdir()
    (root / "index.json").write_text(text)
    store = PlanStore(root)
    assert store.view() == {"plans": []} and "index.json" in capsys.readouterr().err
    store.put("/a/p.html", base())
    assert len(content(PlanStore(root))) == 1
    assert (root / "index.json").read_text() == text and not (root / COPY).exists()


# ── the smaller answers ─────────────────────────────────────────────────────


@pytest.fixture
def two(tmp_path):
    """A mirror of two plans, each with its own follower, the one at `/b` pushed last."""
    store = PlanStore(tmp_path / "plans", clock=Clock())
    keys = [store.put(path, base(), "<p>hi</p>", lineage)["key"] for path, lineage in (("/a/p.html", L1), ("/b/p.html", L2))]
    return store, *keys


def listed(store: PlanStore) -> dict:
    return store.answer(version="1")


def row_revisions(store: PlanStore) -> dict[str, str]:
    return {row["key"]: row["revision"] for row in listed(store)["plans"]}


def test_the_answers_are_the_ones_the_page_is_tested_with(tmp_path):
    """`answers` in the fixture, which `schemas/tests/plan.test.ts` and `ui/tests/unit/plan-reads.test.ts` read too."""
    wanted = {name: answer for name, answer in VECTORS["answers"].items() if name != "_note"}
    wanted["detail"] = copy.deepcopy(wanted["detail"])
    wanted["detail"]["plan"]["plan"] = plan_doc.canonical(base())
    store = PlanStore(tmp_path / "plans", clock=Clock())
    key = store.put("/work/app/docs/plan.html", base(), "<p>hi</p>", L1)["key"]
    whole, row = listed(store)["revision"], row_revisions(store)[key]
    said = {
        "list": listed(store),
        "list_unchanged": store.answer(version="1", known=whole),
        "detail": store.answer(key=key),
        "detail_unchanged": store.answer(key=key, known=row),
        "detail_missing": store.answer(key="0" * 16),
    }
    assert json.loads(json.dumps(said).replace(whole, "r-list").replace(row, "r-row")) == wanted


def test_a_list_row_says_what_the_plan_whole_says(two):
    store, *_keys = two
    whole = store.view()["plans"]
    assert [row["key"] for row in listed(store)["plans"]] == [row["key"] for row in whole]
    for light, full in zip(listed(store)["plans"], whole):
        assert light["title"] == full["plan"]["title"] and light["progress"] == full["view"]["progress"]
        same = ("key", "path", "directory", "synced_at", "followers", "has_page", "completed_at")
        assert {name: light[name] for name in same} == {name: full[name] for name in same}
        assert set(light) == {*same, "revision", "title", "progress"}


def push(store: PlanStore, a: str, _b: str) -> None:
    plan = base()
    plan["title"], plan["steps"][1]["state"] = "Another", "todo"
    plan["steps"][1].pop("claim")
    store.put("/a/p.html", plan)


@pytest.mark.parametrize(
    ("change", "moved"),
    [
        (push, "a"),
        (lambda store, a, b: store.put("/a/p.html", base()), "a"),  # the same plan again: `synced_at` is another
        (lambda store, a, b: store.set_completed(a, True), "a"),
        (lambda store, a, b: store.put("/b/p.html", base(), None, L1), "ab"),  # L1 leaves /a for /b
        (lambda store, a, b: store.forget(a), "a"),
        (lambda store, a, b: store._page_file(a).unlink(), "a"),
    ],
    ids=["another plan", "the same plan again", "marked complete", "a follower that moved", "forgotten", "its page is gone"],
)
def test_every_change_moves_the_revisions_it_should_and_no_other(two, change, moved):
    store, a, b = two
    before, rows = listed(store), row_revisions(store)
    change(store, a, b)
    for version in ("1", None):
        after = store.answer(version=version, known=before["revision"])
        assert "unchanged" not in after and after["revision"] != before["revision"]
    assert listed(store)["plans"] != before["plans"]
    for name, key in (("a", a), ("b", b)):
        answer = store.answer(key=key, known=rows[key])
        assert ("unchanged" in answer) is (name not in moved)
        assert "unchanged" in answer or answer["plan"] == store.get(key)
    whole = {row["key"]: row for row in store.view()["plans"]}
    assert {row["key"]: (row["title"], row["progress"], row["followers"]) for row in listed(store)["plans"]} == {
        key: (row["plan"]["title"], row["view"]["progress"], row["followers"]) for key, row in whole.items()
    }


def test_a_reopen_is_a_change_and_a_second_press_is_none(two):
    store, a, _b = two
    store.set_completed(a, True)
    marked = listed(store)["revision"]
    store.set_completed(a, True)
    assert listed(store)["revision"] == marked
    store.set_completed(a, False)
    assert listed(store)["revision"] != marked


def test_a_plan_that_was_forgotten_and_pushed_again_is_not_the_old_one(two):
    store, a, _b = two
    old = row_revisions(store)[a]
    store.forget(a)
    assert store.answer(key=a, known=old)["plan"] is None
    store.put("/a/p.html", base(), "<p>hi</p>", L1)
    assert "unchanged" not in store.answer(key=a, known=old)


def test_a_restarted_bridge_calls_nothing_unchanged(two, tmp_path):
    store, a, _b = two
    before, row = listed(store), row_revisions(store)[a]
    again = PlanStore(tmp_path / "plans")
    assert "unchanged" not in again.answer(version="1", known=before["revision"])
    assert "unchanged" not in again.answer(key=a, known=row)


def test_an_empty_mirror_has_another_revision_in_each_life_of_the_bridge(tmp_path):
    """The one revision with no row's random mark in it."""
    first, second = (PlanStore(tmp_path / "plans").answer() for _ in range(2))
    assert first["plans"] == second["plans"] == [] and first["revision"] != second["revision"]


def test_a_page_that_appears_is_a_change_by_a_push_or_on_disk(tmp_path):
    store = PlanStore(tmp_path / "plans", clock=Clock())
    key = store.put("/a/p.html", base())["key"]
    for appear in (lambda: store.put("/a/p.html", base(), "<p>hi</p>"), lambda: store._page_file(key).write_text("<p>hi</p>")):
        store._page_file(key).unlink(missing_ok=True)
        before, row = listed(store)["revision"], row_revisions(store)[key]
        appear()
        (light,) = store.answer(version="1", known=before)["plans"]
        assert light["has_page"] is True and store.answer(key=key, known=row)["plan"]["has_page"] is True


@pytest.mark.parametrize("known", ["", "stale", "0" * 32, "x" * 5000, "é\n;", "None"])
def test_a_known_that_is_no_revision_gets_the_whole_answer(two, known):
    store, a, _b = two
    for asked in ({}, {"version": "1"}, {"key": a}):
        assert store.answer(**asked, known=known) == store.answer(**asked)
    assert store.answer(key="0" * 16, known=known)["plan"] is None


def test_what_did_not_move_is_not_built(two, monkeypatch):
    store, a, _b = two
    known, row = listed(store)["revision"], row_revisions(store)[a]
    monkeypatch.setattr(plan_doc, "progress", None)
    assert [row["progress"]["owed"] for row in listed(store)["plans"]] == [4, 4]  # held since the first list
    monkeypatch.setattr(plan_doc, "view", None)
    monkeypatch.setattr(PlanStore, "_summary", None)
    for asked in ({"version": "1", "known": known}, {"known": known}, {"key": a, "known": row}):
        assert store.answer(**asked)["unchanged"] is True


def test_nothing_is_held_for_a_plan_that_is_gone(tmp_path):
    store = PlanStore(tmp_path / "plans", clock=Clock())
    for n in range(12):
        store.put(f"/plans/{n}.html", base())
        listed(store)
    store.forget(plan_key("/plans/5.html"))
    assert set(store._marks) == set(store._headlines) == set(store._plans) and len(store._plans) == 11 and not store._owed


def test_an_answer_read_while_plans_are_pushed_is_never_older_than_its_revision(tmp_path):
    """A revision given with rows from before it would keep a page on them for good."""
    store = PlanStore(tmp_path / "plans")
    key = store.put("/a/p.html", {**base(), "title": "T0"})["key"]
    seen: dict[str, str] = {}
    failed: list[str] = []
    stop = threading.Event()

    def note(revision: str, title: str) -> None:
        if seen.setdefault(revision, title) != title:
            failed.append(revision)

    def read() -> None:
        while not stop.is_set():
            for version in ("1", None):
                answer = store.answer(version=version)
                (row,) = answer["plans"]
                note(answer["revision"], row["title"] if version else row["plan"]["title"])
            detail = store.answer(key=key)
            note(f"row {detail['revision']}", detail["plan"]["plan"]["title"])

    readers = [threading.Thread(target=read) for _ in range(3)]
    for reader in readers:
        reader.start()
    for n in range(1, 60):
        store.put("/a/p.html", {**base(), "title": f"T{n}"})
    stop.set()
    for reader in readers:
        reader.join()
    assert not failed and listed(store)["plans"][0]["title"] == "T59"


# ── who is told ─────────────────────────────────────────────────────────────


@pytest.fixture
def told(two):
    """The mirror, its two keys, and what each telling could already read: the revision of the list."""
    store, a, b = two
    heard: list[str] = []
    store.watch(lambda: heard.append(listed(store)["revision"]))
    return store, a, b, heard


@pytest.mark.parametrize(
    "change",
    [
        push,
        lambda store, a, b: store.set_completed(a, True),
        lambda store, a, b: store.forget(a),
        lambda store, a, b: store.put("/b/p.html", base(), None, L1),
    ],
    ids=["a push", "marked complete", "forgotten", "a push that takes a follower"],
)
def test_a_write_tells_once_after_its_revision_moved(told, change):
    """Told inside the lock, the listener's own read would never return."""
    store, a, b, heard = told
    before = listed(store)["revision"]
    change(store, a, b)
    assert heard == [listed(store)["revision"]] and heard != [before]
    store.look_for_pages()
    assert len(heard) == 1, "the store's own page files are no news"


def test_what_changed_nothing_tells_nobody(told):
    store, a, _b, heard = told
    store.set_completed(a, False)
    store.set_completed("0" * 16, True)
    store.forget("0" * 16)
    store.look_for_pages()
    with pytest.raises(PlanError):
        store.put("relative.html", base())
    assert heard == []


def test_a_write_that_the_disk_refused_is_told_when_the_answer_moved(told, wrote):
    """What is in memory is what a page is answered, on the disk or not."""
    store, a, _b, heard = told
    wrote.refuse = lambda name: True
    assert store.set_completed(a, True)["completed_at"] is not None
    assert heard == [listed(store)["revision"]] and store.get(a)["completed_at"] is not None


def test_a_page_file_that_comes_or_goes_by_another_hand_is_told_once(told):
    store, a, b, heard = told
    store._page_file(b).unlink(missing_ok=True)
    store.look_for_pages()
    for move in (lambda: store._page_file(b).write_text("<p>new</p>"), lambda: store._page_file(b).unlink()):
        heard.clear()
        move()
        (store._root / "notes.html").write_text("no plan's page")
        store.look_for_pages()
        store.look_for_pages()
        assert heard == [listed(store)["revision"]]
    with store._lock:  # a write is on its way: it is not waited for
        store._page_file(a).unlink()
        store.look_for_pages()
    assert len(heard) == 1
    store.look_for_pages()
    assert len(heard) == 2


# ── the routes ──────────────────────────────────────────────────────────────


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    """A real handler on a real port, with two live sessions and no tmux behind them."""
    live = {
        "wt-one": {"title": None, "attached": False, "cwd": str(tmp_path), "profile": None, "lineage": {"id": L1}},
        "plain": {"title": None, "attached": False, "cwd": str(tmp_path), "profile": None},
    }
    monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: copy.deepcopy(live))
    store = PlanStore(tmp_path / "plans")
    handler = build_status_handler(
        store=StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1, "started_at": 0},
        control=ShutdownControl("status-only"),
        pane_sessions=PaneSessionCache(read=lambda: {"%7": "wt-one"}),
        plans=store,
    )
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], store
    httpd.shutdown()
    httpd.server_close()


def call(port, method, path, body=None, headers=None):
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request(
        method,
        path,
        body=json.dumps(body) if body is not None else None,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    response = conn.getresponse()
    raw = response.read()
    conn.close()
    return response, raw


def test_a_push_lands_and_get_plans_serves_it(bridge):
    port, _store = bridge
    response, raw = call(
        port, "POST", "/plan", {"path": "/a/plan.html", "plan": base(), "page": "<p>hi</p>"}, {"X-VC-Pane": "%7"}
    )
    assert response.status == 200 and json.loads(raw) == {"ok": True, "key": plan_key("/a/plan.html")}
    response, raw = call(port, "GET", "/plans")
    (row,) = json.loads(raw)["plans"]
    assert response.status == 200 and response.getheader("Cache-Control") == "no-store"
    assert row["followers"] == [L1] and row["has_page"] is True and row["view"]["status"]["1.2"] == "doing"


def test_every_verb_moves_the_count_that_snapshot_and_the_stream_tell(bridge):
    """The hint is on the stream by the time the verb has answered, and a read that begins then has the change."""
    port, store = bridge
    revs = lambda: json.loads(call(port, "GET", "/snapshot")[1])["changes"]["revs"]  # noqa: E731
    assert revs() == {"plans": 0}, "advertised before the first change"
    stream = HTTPConnection("127.0.0.1", port, timeout=5)
    stream.request("GET", "/events")
    frames = stream.getresponse()

    def hints() -> list[tuple[str, int]]:
        """The next two `changed` frames: any other is another matter's."""
        found: list[tuple[str, int]] = []
        while len(found) < 2:
            if frames.readline() == b"event: changed\n":
                hint = json.loads(frames.readline().removeprefix(b"data: "))
                found.append((hint["domain"], hint["rev"]))
        return found

    key = plan_key("/a/p.html")
    verbs = [
        ("/plan", {"path": "/a/p.html", "plan": base(), "page": "<p>hi</p>"}, 200),
        ("/plan/complete", {"key": key, "completed": True}, 200),
        ("/plan/forget", {"key": key}, 200),
    ]
    known = None
    for rev, (path, body, status) in enumerate(verbs, start=1):
        assert call(port, "POST", path, body)[0].status == status
        assert hints() == [("plans", rev), ("lead", rev)], "a run's plan is in `/lead/state`"
        answer = json.loads(call(port, "GET", f"/plans?list=1&known={known}")[1])
        assert "unchanged" not in answer
        known = answer["revision"]
        assert revs() == {"plans": rev}
    for path, body in (("/plan/forget", {"key": key}), ("/plan/complete", {"key": key, "completed": True}), ("/plan", {})):
        assert call(port, "POST", path, body)[0].status in (400, 404)
    assert revs() == {"plans": 3}, "a refusal is no change"
    call(port, *("POST", "/plan", verbs[0][1]))
    store._page_file(key).unlink()
    assert revs() == {"plans": 5}, "and a page file that went is one"
    stream.close()


def test_plain_get_plans_is_what_it_was_with_a_revision_beside_it(bridge):
    port, store = bridge
    store.put("/a/plan.html", base(), "<p>hi</p>", L1)
    body = json.loads(call(port, "GET", "/plans")[1])
    assert set(body) == {"plans", "revision"} and body["plans"] == store.view()["plans"]
    for query in ("?list=2", "?list=", "?view=list", "?known=", "?known=stale"):  # nothing this bridge knows
        assert json.loads(call(port, "GET", f"/plans{query}")[1]) == body
    response, raw = call(port, "GET", f"/plans?known={body['revision']}")
    assert response.status == 200 and json.loads(raw) == {"revision": body["revision"], "unchanged": True}


def test_the_list_and_one_plan_over_http_are_never_stored(bridge):
    port, store = bridge
    key = store.put("/a/plan.html", base())["key"]
    for query in ("", "?list=1", f"?list=1&known={listed(store)['revision']}", f"?key={key}", "?key=" + "0" * 16):
        response, raw = call(port, "GET", f"/plans{query}")
        assert response.status == 200 and response.getheader("Cache-Control") == "no-store", query
        assert response.getheader("ETag") is None
    assert json.loads(raw) == VECTORS["answers"]["detail_missing"]
    assert json.loads(call(port, "GET", f"/plans?key={key}")[1])["plan"] == store.get(key)


@pytest.mark.parametrize("key", ["", "../index", "0" * 15, "0" * 17, "A" * 16])
def test_a_key_that_is_none_is_a_400(bridge, key):
    port, _store = bridge
    assert call(port, "GET", f"/plans?key={key}")[0].status == 400


def test_another_site_gets_no_smaller_answer_either(bridge):
    port, store = bridge
    key = store.put("/a/plan.html", base())["key"]
    for query in ("?list=1", f"?key={key}"):
        for headers in ({"Origin": "https://evil.example"}, {"Host": "evil.example"}):
            response, raw = call(port, "GET", f"/plans{query}", headers=headers)
            assert response.status == 403 and b"plan.html" not in raw


def test_a_session_with_no_lineage_pushes_without_following(bridge):
    port, store = bridge
    call(port, "POST", "/plan", {"path": "/a/plan.html", "plan": base(), "session": "plain"})
    assert store.view()["plans"][0]["followers"] == []


def test_a_bad_push_is_a_400_with_the_reason(bridge):
    port, store = bridge
    response, raw = call(port, "POST", "/plan", {"path": "/a/plan.html", "plan": {"format": "x"}})
    assert response.status == 400 and "not a valid plan" in json.loads(raw)["error"] and store.view() == {"plans": []}


def test_a_page_from_another_site_cannot_push(bridge):
    port, store = bridge
    response, _ = call(port, "POST", "/plan", {"path": "/a/plan.html", "plan": base()}, {"Origin": "https://evil.example"})
    assert response.status == 403 and store.view() == {"plans": []}


def test_the_page_is_served_confined(bridge):
    port, _store = bridge
    page = plan_page.new_page(base())
    call(port, "POST", "/plan", {"path": "/a/plan.html", "plan": base(), "page": page})
    response, raw = call(port, "GET", f"/plan/page?plan={plan_key('/a/plan.html')}")
    assert response.status == 200 and raw.decode() == page
    assert response.getheader("Content-Type") == "text/html; charset=utf-8"
    policies = response.headers.get_all("Content-Security-Policy")
    assert PAGE_POLICY in policies and any(policy.startswith("frame-ancestors") for policy in policies)
    assert (
        PAGE_POLICY.startswith("sandbox allow-scripts;")
        and "allow-same-origin" not in PAGE_POLICY
        and "default-src 'none'" in PAGE_POLICY
    )
    assert response.getheader("X-Content-Type-Options") == "nosniff" and response.getheader("Cache-Control") == "no-store"


def test_an_unknown_page_is_a_404(bridge):
    port, _store = bridge
    for query in ("plan=" + "0" * 16, "plan=../index", ""):
        assert call(port, "GET", f"/plan/page?{query}")[0].status == 404


def test_mine_is_the_plan_the_caller_last_pushed(bridge):
    port, _store = bridge
    response, raw = call(port, "POST", "/plan/mine", {}, {"X-VC-Pane": "%7"})
    assert response.status == 200 and json.loads(raw)["path"] is None
    call(port, "POST", "/plan", {"path": "/a/plan.html", "plan": base()}, {"X-VC-Pane": "%7"})
    assert json.loads(call(port, "POST", "/plan/mine", {}, {"X-VC-Pane": "%7"})[1])["path"] == "/a/plan.html"
    assert json.loads(call(port, "POST", "/plan/mine", {"session": "plain"})[1])["path"] is None


def test_a_bridge_built_without_a_mirror_answers_503(tmp_path):
    handler = build_status_handler(
        store=StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1, "started_at": 0},
        control=ShutdownControl("status-only"),
    )
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        port = httpd.server_address[1]
        assert call(port, "GET", "/plans")[0].status == 503
        assert call(port, "POST", "/plan", {"path": "/a/plan.html", "plan": base()})[0].status == 503
    finally:
        httpd.shutdown()
        httpd.server_close()


# ── the CLI against the handler ─────────────────────────────────────────────


def test_a_tick_from_the_cli_moves_the_mirror(bridge, tmp_path, monkeypatch):
    port, store = bridge
    monkeypatch.setenv("TLDRACK_STATUS_PORT", str(port))
    monkeypatch.setenv("TMUX_PANE", "%7")
    monkeypatch.setattr(mission_cli, "own_session", lambda: "wt-one")
    monkeypatch.setattr(plan_cli, "own_session", lambda: "wt-one")
    path = tmp_path / "plan.html"
    path.write_text(plan_page.new_page(base()), encoding="utf-8")

    def run(*args: str):
        return CliRunner().invoke(plan_cli.plan, list(args), catch_exceptions=False)

    assert run("claim", "2.1", "--plan", str(path)).exit_code == 0
    (row,) = store.view()["plans"]
    assert row["path"] == str(path) and row["followers"] == [L1] and row["view"]["status"]["2.1"] == "doing"
    assert store.page(row["key"]) == path.read_text(encoding="utf-8")
    # Now the rack knows which plan this session follows: no --plan needed.
    result = run("done", "1.2", "PR #2")
    assert result.exit_code == 0 and store.view()["plans"][0]["view"]["status"]["1.2"] == "done"
    assert run("status").output.startswith("A faster first load — 2 / 4 done")
