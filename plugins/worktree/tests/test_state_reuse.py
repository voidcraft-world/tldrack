"""`/state` between two git listings: what is reused (`plugin.GitSnapshot`) and what stays live, on real repositories.

The oracle is the same plugin with its listing thrown away: whatever moves while a listing is still good, the answer
built on it must equal the one built from nothing, whole.
"""

from __future__ import annotations

import copy
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_auto_cleanup import Farm, make_farm

from worktree import branches as branches_mod
from worktree import names
from worktree import plugin as plugin_mod
from worktree.plugin import STATE_TTL_SECONDS, WorktreePlugin
from worktree.task_groups import new_group

PARENT = {"parent_id": "00000000-0000-4000-8000-000000000001", "parent_name": "parent"}


class Rack:
    """A farm's plugin on a clock the test moves, with its git listings counted."""

    def __init__(self, farm: Farm, monkeypatch) -> None:
        self.farm = farm
        self.now = 1000.0
        self.listings = 0
        self.dirt: dict[str, bool] = {}
        monkeypatch.setattr(plugin_mod, "time", SimpleNamespace(monotonic=lambda: self.now, time=time.time))
        real = plugin_mod.list_worktrees

        def counted(root: Path) -> list[dict]:
            self.listings += 1
            return real(root)

        monkeypatch.setattr(plugin_mod, "list_worktrees", counted)
        monkeypatch.setattr(
            branches_mod, "dirty_sweep", lambda paths, _budget, **_kw: {p: self.dirt.get(p, False) for p in paths}
        )
        self.plugin = farm.plugin()
        self.plugin._clock = lambda: self.now
        # Background work runs where it is asked for, so that no answer depends on a thread's luck.
        self.plugin._start_background = lambda target, _name: target()
        self.settle()

    def settle(self) -> None:
        """Until the background proofs have nothing left to say."""
        said = None
        while (answer := self.uncached()) != said:
            said = answer

    def state(self) -> dict:
        return self.plugin.handle_get("/state", {})[1]

    def uncached(self) -> dict:
        self.plugin._cache = None
        self.plugin._landing_memo = None
        return self.state()

    def tree(self, branch: str) -> dict:
        return next(tree for tree in self.state()["worktree_trees"] if tree["branch"] == branch)


@pytest.fixture
def rack(tmp_path, monkeypatch) -> Rack:
    farm = make_farm(tmp_path, monkeypatch)
    farm.tree("feat/open", landed=False)
    farm.tree("feat/shipped")
    farm.tree("feat/empty", work=False)
    farm.git("worktree", "add", "-q", "--detach", str(tmp_path / "elsewhere"))
    return Rack(farm, monkeypatch)


# Every overlay, one move each. None of them runs git or drops the listing.


def dirt_changes(rack: Rack) -> None:
    rack.plugin._dirty.asking(str(rack.farm.trees / "feat-open"))(True)


def a_pull_request_opens(rack: Rack) -> None:
    url = "https://example.com/pull/7"
    pr = {"number": 7, "state": "open", "url": url, "head_oid": rack.farm.git("rev-parse", "feat/open"), "base_ref": "main"}
    rack.plugin._pr_index.replace({**rack.farm.prs, "feat/open": pr}, time.time() + 1)


def an_open_one_gets_its_merge_word(rack: Rack) -> None:
    a_pull_request_opens(rack)
    rack.state()
    rack.plugin._merge_words.replace({7: "checks"})


def a_pull_request_merges(rack: Rack) -> None:
    a_pull_request_opens(rack)
    assert rack.tree("feat/open")["landing"] is None
    pr = {**rack.plugin._pr_index.snapshot()[1]["feat/open"], "state": "merged", "merged_at": "2036-01-01T00:00:00Z"}
    rack.plugin._pr_index.replace({**rack.farm.prs, "feat/open": pr}, time.time() + 2)


def the_button_made_a_pull_request(rack: Rack) -> None:
    rack.plugin._store.set("feat/empty", status="open", url="https://example.com/pull/9")
    rack.plugin._invalidate()  # as `/pr` does: the row's own half of it is part of the listing


def a_cleanup_runs(rack: Rack) -> None:
    assert rack.plugin._cleanups.claim("feat/shipped")


def a_cleanup_fails(rack: Rack) -> None:
    a_cleanup_runs(rack)
    rack.state()
    rack.plugin._cleanups.fail("feat/shipped", "in use")


def a_create_begins(rack: Rack) -> None:
    assert rack.plugin._creates.claim("feat/new")


def a_create_moves_on(rack: Rack) -> None:
    assert rack.plugin._creates.claim("feat/open")
    rack.state()
    rack.plugin._creates.advance("feat/open", "session")


def a_task_group_starts(rack: Rack) -> None:
    rack.plugin._groups.create(new_group({"label": "Soup", "start_sha": "a" * 40, "workers": [{"branch": "batch/a"}]}, PARENT))


OVERLAYS = [
    dirt_changes,
    a_pull_request_opens,
    an_open_one_gets_its_merge_word,
    a_pull_request_merges,
    the_button_made_a_pull_request,
    a_cleanup_runs,
    a_cleanup_fails,
    a_create_begins,
    a_create_moves_on,
    a_task_group_starts,
]


@pytest.mark.parametrize("move", OVERLAYS, ids=lambda move: move.__name__)
def test_an_overlay_shows_at_once_and_as_an_uncached_answer_would(rack, move):
    before = rack.state()
    move(rack)
    after = rack.state()
    assert after != before, "the move is one a page can see"
    assert after == rack.uncached()


def test_every_overlay_moves_on_one_listing(rack):
    rack.state()
    listed = rack.listings
    for move in (dirt_changes, an_open_one_gets_its_merge_word, a_cleanup_fails, a_create_moves_on, a_task_group_starts):
        move(rack)
        rack.state()
    assert rack.listings == listed
    warm = rack.state()
    assert warm == rack.uncached() and rack.listings == listed + 1


def test_reads_leave_the_listing_as_it_was(rack):
    rack.state()
    kept = rack.plugin._cache
    was = copy.deepcopy(kept._replace(by_branch=dict(kept.by_branch)))
    for move in (dirt_changes, an_open_one_gets_its_merge_word, a_cleanup_fails, a_create_moves_on):
        move(rack)
        rack.state()
    assert rack.plugin._cache is kept
    assert kept._replace(by_branch=dict(kept.by_branch)) == was
    with pytest.raises(TypeError):
        kept.by_branch["feat/open"] = {}


def test_the_bytes_move_only_with_what_they_say(rack):
    """The bridge answers 304 to a page that holds these very bytes (its `revalidate.py`)."""

    def sent() -> str:
        return json.dumps(rack.state())

    first = sent()
    assert sent() == first
    rack.plugin._invalidate()
    assert sent() == first, "git was read again and said the same"
    tree = str(rack.farm.trees / "feat-open")
    for start, stop in (
        (lambda: rack.plugin._creates.claim("feat/new"), lambda: rack.plugin._creates.drop("feat/new")),
        (lambda: rack.plugin._cleanups.claim("feat/open"), lambda: rack.plugin._cleanups.finish("feat/open")),
        (lambda: rack.plugin._dirty.asking(tree)(True), lambda: rack.plugin._dirty.asking(tree)(False)),
    ):
        start()
        assert sent() != first
        stop()
        assert sent() == first


def test_what_changed_outside_is_found_when_the_ttl_ends_and_not_later(rack):
    rack.state()
    rack.farm.tree("feat/outside", landed=False)
    rack.farm.commit(rack.farm.trees / "feat-open", "more")
    rack.farm.git("worktree", "remove", "--force", str(rack.farm.trees / "feat-empty"))
    rack.now += STATE_TTL_SECONDS - 0.01
    assert "feat/outside" not in [tree["branch"] for tree in rack.state()["worktree_trees"]]
    rack.now += 0.01
    found = rack.state()
    assert {tree["branch"] for tree in found["worktree_trees"]} == {"feat/open", "feat/shipped", None, "feat/outside"}
    assert {row["branch"]: row["ahead"] for row in found["worktrees"]}["feat/open"] == 2
    rack.now += STATE_TTL_SECONDS  # the new tree's content proof came after its first listing was judged
    assert rack.state() == rack.uncached()


def test_an_invalidation_drops_everything_that_came_from_the_listing(rack):
    rack.state()
    rack.farm.git("branch", "-m", "feat/open", "feat/renamed")
    rack.plugin._invalidate()
    assert rack.tree("feat/renamed")["has_work"] is True
    snapshot = rack.plugin._git_snapshot()
    assert "feat/renamed" in snapshot.by_branch and "feat/open" not in snapshot.by_branch


def test_a_read_that_starts_after_a_change_never_misses_it(rack):
    """Four readers against a writer that makes trees: an invalidation is the promise the next read holds."""
    made: list[str] = []
    missed: list[tuple] = []
    failed: list[BaseException] = []
    over = threading.Event()

    def read() -> None:
        try:
            while not over.is_set():
                promised = list(made)
                answer = rack.state()
                drawn = {tree["branch"] for tree in answer["worktree_trees"]}
                rows = {row["branch"] for row in answer["worktrees"]}
                missed.extend((branch,) for branch in promised if branch not in drawn or branch not in rows)
        except BaseException as exc:  # noqa: BLE001 — a reader that died must fail the test, not end quietly
            failed.append(exc)

    readers = [threading.Thread(target=read) for _ in range(4)]
    for reader in readers:
        reader.start()
    for n in range(4):
        rack.farm.git("worktree", "add", "-q", "-b", f"feat/n{n}", str(rack.farm.trees / f"feat-n{n}"))
        rack.plugin._invalidate()
        made.append(f"feat/n{n}")
        time.sleep(0.05)
    over.set()
    for reader in readers:
        reader.join(20)
    assert not failed and not missed
    rack.settle()
    rack.plugin._cleanups.claim("feat/n0")
    assert rack.state() == rack.uncached()


def test_two_repositories_share_nothing(tmp_path, monkeypatch):
    racks = []
    for name in ("one", "two"):
        farm = make_farm(tmp_path / name, monkeypatch)
        farm.tree("feat/same", landed=False)
        racks.append(Rack(farm, monkeypatch))
    one, two = racks
    two.farm.commit(two.farm.trees / "feat-same", "more")
    two.plugin._invalidate()
    dirt = two.farm.trees / "feat-same"
    two.plugin._dirty.asking(str(dirt))(True)
    first, second = one.state()["worktrees"][0], two.state()["worktrees"][0]
    assert (first["branch"], first["ahead"], first["dirty"]) == ("feat/same", 1, False)
    assert (second["branch"], second["ahead"], second["dirty"]) == ("feat/same", 2, True)
    assert first["path"].startswith(str(one.farm.trees)) and second["path"].startswith(str(two.farm.trees))


def test_the_answer_holds_no_part_a_page_did_not_have_before(rack):
    """The paths a listing keeps for itself are absolute: they stay out of the answer's trees."""
    assert {key for tree in rack.state()["worktree_trees"] for key in tree} == {
        "path",
        "branch",
        "pr",
        "landing",
        "has_work",
        "dirty",
    }
    json.dumps(rack.state())


# ── One rebuild asks each thing once ─────────────────────────────────────────


def test_a_rebuild_walks_the_worktrees_once(rack, monkeypatch):
    asked: list[list[str]] = []
    real = branches_mod.create_mod.run_bounded
    monkeypatch.setattr(
        branches_mod.create_mod, "run_bounded", lambda command, *a, **kw: (asked.append(command), real(command, *a, **kw))[1]
    )
    listed = rack.listings
    rack.uncached()
    sweeps = [command for command in asked if "for-each-ref" in command]
    assert rack.listings == listed + 1 and len(sweeps) == 1
    assert branches_mod.WORKTREE_PATH_FIELD not in sweeps[0][-1], "git lists every worktree again for that field"


def test_a_rebuild_resolves_the_root_and_the_main_checkout_once(rack, monkeypatch):
    resolved: list[str] = []
    monkeypatch.setattr(plugin_mod, "resolved_path", lambda path: (resolved.append(str(path)), names.resolved_path(path))[1])
    rack.uncached()
    trees = len(rack.plugin._git_snapshot().trees) + 1
    assert resolved.count(str(rack.plugin._root)) == 1
    assert len(resolved) == 2 * trees + 2


def test_a_sweep_without_the_checkouts_says_the_rest_alike(rack):
    root = rack.farm.main
    whole, _caps, _error = branches_mod.sweep_refs(root, "main")
    lean, _caps, _error = branches_mod.sweep_refs(root, "main", worktree_paths=False)
    assert [row.pop("worktree_path") for row in whole].count(None) == 0
    assert lean == whole, "and it has no `worktree_path` that would read as checked out nowhere"


@pytest.mark.parametrize("ahead_behind", [True, False])
def test_the_format_and_its_parser_leave_out_the_same_fields(ahead_behind):
    fields = branches_mod.ref_fields(ahead_behind=ahead_behind, worktree_paths=False)
    text = branches_mod.FIELD_SEP.join("3 4" if field == branches_mod.AHEAD_BEHIND_FIELD else field for field in fields)
    (row,) = branches_mod.parse_for_each_ref(text, "main", ahead_behind=ahead_behind, worktree_paths=False)
    assert (row["branch"], row["subject"], row["author"]) == ("refname:short", "subject", "authorname")
    assert (row["ahead"], row["behind"]) == ((3, 4) if ahead_behind else (None, None))
    assert branches_mod.parse_for_each_ref(text, "main", ahead_behind=ahead_behind) == [], "another format's line is no row"


class TestTheResolvedRule:
    def test_a_sibling_with_the_roots_name_in_front_is_outside(self):
        assert not names.is_managed_path("/tmp/wt-rootling/feature", Path("/tmp/wt-root"))

    def test_everything_is_inside_the_filesystem_root_but_itself(self):
        assert names.is_managed_path("/tmp", Path("/")) and not names.is_managed_path("/", Path("/"))

    def test_a_symlink_is_judged_by_where_it_leads(self, tmp_path):
        (tmp_path / "root").mkdir()
        (tmp_path / "outside").mkdir()
        (tmp_path / "root" / "way-out").symlink_to(tmp_path / "outside")
        (tmp_path / "alias").symlink_to(tmp_path / "root")
        assert not names.is_managed_path(tmp_path / "root" / "way-out", tmp_path / "root")
        assert names.is_managed_path(tmp_path / "root" / "feature", tmp_path / "alias")

    def test_what_is_no_path_is_inside_nothing(self):
        assert names.resolved_path(None) is None and names.resolved_path("") is None
        assert not names.is_inside(None, "/tmp") and not names.is_inside("/tmp/a", None)


def test_a_plugin_starts_with_no_listing(rack):
    assert WorktreePlugin(rack.farm.host, rack.plugin._repo)._cache is None
