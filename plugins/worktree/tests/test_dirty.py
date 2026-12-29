"""The dirty tier (`worktree/dirty.py`) and `GET /state` on top of it.

`/state` used to run `git status` for every worktree on the request thread and
took 4–5 s a recompute; these pin that it never does again, and that the tier
it reads instead is single-flight, TTL'd and honest about what it has not seen.
"""

import os
import subprocess
import tempfile

import pytest

from worktree.dirty import REST_FACTOR, DirtyTier, git_used_at


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class Sweeps:
    """A recording sweep plus a thread starter that only queues."""

    def __init__(self, answer=None) -> None:
        self.calls: list[list[str]] = []
        self.queued: list = []
        self.answer = answer if answer is not None else (lambda path: path.endswith("dirty"))

    def sweep(self, paths, _budget):
        self.calls.append(list(paths))
        return {path: self.answer(path) for path in paths}

    def start(self, target) -> None:
        self.queued.append(target)

    def run(self) -> None:
        while self.queued:
            self.queued.pop(0)()


WALL = 1_000_000_000.0


def make_tier(sweeps: Sweeps, clock: FakeClock, on_swept=None, used=None) -> DirtyTier:
    return DirtyTier(
        sweep=lambda: sweeps.sweep,
        ttl_seconds=20.0,
        budget_seconds=15.0,
        start_thread=sweeps.start,
        clock=clock,
        on_swept=on_swept,
        used_at=lambda path: (used or {}).get(path, 0.0),
        wall=lambda: WALL,
    )


class TestRead:
    def test_a_cold_read_answers_unknown_and_sweeps_in_the_background(self):
        sweeps, clock = Sweeps(), FakeClock()
        tier = make_tier(sweeps, clock)
        assert tier.read(["/a", "/b-dirty"]) == {"/a": None, "/b-dirty": None}
        assert sweeps.calls == [] and len(sweeps.queued) == 1  # nothing ran inline
        sweeps.run()
        assert tier.read(["/a", "/b-dirty"]) == {"/a": False, "/b-dirty": True}

    def test_one_sweep_at_a_time(self):
        sweeps, clock = Sweeps(), FakeClock()
        tier = make_tier(sweeps, clock)
        tier.read(["/a"])
        tier.read(["/a"])
        tier.read(["/a", "/new"])
        assert len(sweeps.queued) == 1

    def test_fresh_answers_do_not_sweep_until_the_ttl_lapses(self):
        sweeps, clock = Sweeps(), FakeClock()
        tier = make_tier(sweeps, clock)
        tier.read(["/a"])
        sweeps.run()
        clock.advance(19.0)
        tier.read(["/a"])
        assert sweeps.queued == []
        clock.advance(1.0)
        tier.read(["/a"])
        assert len(sweeps.queued) == 1

    def test_a_path_it_has_never_seen_is_due_at_once(self):
        sweeps, clock = Sweeps(), FakeClock()
        tier = make_tier(sweeps, clock)
        tier.read(["/a"])
        sweeps.run()
        assert tier.read(["/a", "/b"])["/b"] is None
        sweeps.run()
        # Only the new one: "/a" was read a moment ago.
        assert sweeps.calls[-1] == ["/b"]

    def test_a_tree_git_cannot_read_stays_unknown_never_clean(self):
        sweeps, clock = Sweeps(answer=lambda path: None if path == "/far" else False), FakeClock()
        tier = make_tier(sweeps, clock)
        tier.read(["/a", "/far"])
        sweeps.run()
        assert tier.read(["/a", "/far"]) == {"/a": False, "/far": None}

    def test_a_background_sweep_says_when_it_landed(self):
        landed = []
        sweeps, clock = Sweeps(), FakeClock()
        tier = make_tier(sweeps, clock, on_swept=lambda: landed.append(1))
        tier.read(["/a"])
        assert landed == []
        sweeps.run()
        assert landed == [1]

    def test_a_crashed_sweep_frees_the_slot(self):
        def boom(_paths, _budget):
            raise RuntimeError("git vanished")

        queued, clock = [], FakeClock()
        logs: list[str] = []
        tier = DirtyTier(
            sweep=lambda: boom, ttl_seconds=20.0, budget_seconds=15.0, start_thread=queued.append, clock=clock, log=logs.append
        )
        tier.read(["/a"])
        queued.pop()()
        assert tier.read(["/a"]) == {"/a": None}
        assert "git vanished" in logs[0]
        clock.advance(20.0)
        tier.read(["/a"])
        assert len(queued) == 1  # due again, and nothing wedged the slot

    def test_a_thread_that_will_not_start_frees_the_slot(self):
        def no_threads(_target):
            raise RuntimeError("can't start new thread")

        tier = DirtyTier(
            sweep=lambda: lambda paths, _b: {}, ttl_seconds=20.0, budget_seconds=15.0, start_thread=no_threads, clock=FakeClock()
        )
        assert tier.read(["/a"]) == {"/a": None}
        assert tier._running is False


class ShortSweeps(Sweeps):
    """A sweep whose budget reaches `reach` paths, each taking `cost` seconds."""

    def __init__(self, clock: FakeClock, reach: int, cost: float = 5.0) -> None:
        super().__init__()
        self.clock, self.reach, self.cost = clock, reach, cost

    def sweep(self, paths, budget):
        reached = paths[: self.reach]
        self.clock.advance(self.cost * len(reached))
        return super().sweep(reached, budget)


class TestWhichTreeGoesFirst:
    def test_the_tree_git_was_used_in_last_goes_first(self):
        clock = FakeClock()
        sweeps = ShortSweeps(clock, reach=1)
        tier = make_tier(sweeps, clock, used={"/old": WALL - 900_000, "/busy": WALL - 30, "/idle": WALL - 90_000})
        tier.read(["/old", "/idle", "/busy"])
        sweeps.run()
        assert sweeps.calls[0] == ["/busy"]

    def test_a_tree_never_read_goes_before_one_in_use(self):
        clock, used = FakeClock(), {"/busy": WALL}
        sweeps = ShortSweeps(clock, reach=1)
        tier = make_tier(sweeps, clock, used=used)
        tier.read(["/busy"])
        sweeps.run()
        used["/busy"] = WALL + 1
        clock.advance(5.0 * REST_FACTOR)
        tier.read(["/busy", "/a", "/b"])
        sweeps.run()
        assert sweeps.calls == [["/busy"], ["/a"], ["/b"]]

    def test_a_tree_in_use_does_not_starve_the_others(self):
        clock, used = FakeClock(), {"/busy": WALL}
        sweeps = ShortSweeps(clock, reach=1)
        tier = make_tier(sweeps, clock, used=used)
        tier.read(["/busy", "/a", "/b"])
        sweeps.run()  # the first round reads all three
        clock.advance(5.0 * REST_FACTOR)
        sweeps.calls.clear()
        for beat in range(6):
            used["/busy"] = WALL + beat  # somebody commits in it before every sweep
            tier.read(["/busy", "/a", "/b"])
            sweeps.run()
            clock.advance(5.0 * REST_FACTOR)
        assert {call[0] for call in sweeps.calls} == {"/busy", "/a", "/b"}

    def test_a_commit_makes_an_answered_tree_overdue(self):
        paths = ["/a", "/b", "/c", "/d"]
        clock, used = FakeClock(), dict.fromkeys(paths, WALL - 5_000)
        sweeps = ShortSweeps(clock, reach=4)
        tier = make_tier(sweeps, clock, used=used)
        tier.read(paths)
        sweeps.run()
        sweeps.reach = 2
        used["/d"] = WALL - 1
        clock.advance(20.0 * REST_FACTOR)
        tier.read(paths)
        sweeps.run()
        assert "/d" in sweeps.calls[-1]


class TestGitUsedAt:
    def test_reads_a_worktrees_own_git_directory(self, tmp_path):
        own, tree = tmp_path / "repo/.git/worktrees/x", tmp_path / "x"
        own.mkdir(parents=True)
        tree.mkdir()
        (tree / ".git").write_text(f"gitdir: {own}\n")
        (own / "HEAD").write_text("ref: refs/heads/x\n")
        (own / "index").write_text("")
        os.utime(own / "HEAD", (100, 100))
        os.utime(own / "index", (200, 200))
        assert git_used_at(str(tree)) == 200

    def test_a_tree_that_is_gone_reads_as_never_used(self, tmp_path):
        assert git_used_at(str(tmp_path / "gone")) == 0.0


class TestSweepIfDue:
    def test_runs_inline_when_due_and_skips_when_fresh(self):
        sweeps, clock = Sweeps(), FakeClock()
        tier = make_tier(sweeps, clock)
        assert tier.sweep_if_due(["/x-dirty"]) == {"/x-dirty": True}
        assert len(sweeps.calls) == 1 and sweeps.queued == []
        clock.advance(4.0)
        tier.sweep_if_due(["/x-dirty"])
        assert len(sweeps.calls) == 1

    def test_never_waits_on_a_background_sweep_in_flight(self):
        sweeps, clock = Sweeps(), FakeClock()
        tier = make_tier(sweeps, clock)
        tier.read(["/a"])  # a background sweep is claimed but has not run
        assert tier.sweep_if_due(["/a"]) == {"/a": None}
        assert sweeps.calls == []

    def test_an_inline_sweep_does_not_announce_itself(self):
        # Its caller (the harbor runner) already holds the answer; dropping the
        # harbor's cache for it would rebuild the document for nothing.
        landed = []
        tier = make_tier(Sweeps(), FakeClock(), on_swept=lambda: landed.append(1))
        tier.sweep_if_due(["/a"])
        assert landed == []


class Budgeted:
    """A sweep whose budget covers `reach` paths, and what each pass was asked and read."""

    def __init__(self, clock: FakeClock, *, reach: int, seconds_each: float = 0.5) -> None:
        self.clock, self.reach, self.seconds_each = clock, reach, seconds_each
        self.passes: list[list[str]] = []
        self.dirty: set[str] = set()

    def sweep(self, paths, _budget):
        read = paths[: self.reach]
        self.passes.append(read)
        self.clock.advance(self.seconds_each * len(read))
        return {path: path in self.dirty for path in read}


def large(clock: FakeClock, budgeted: Budgeted, queued: list, landed: list | None = None) -> DirtyTier:
    return DirtyTier(
        sweep=lambda: budgeted.sweep,
        ttl_seconds=20.0,
        budget_seconds=15.0,
        start_thread=queued.append,
        clock=clock,
        on_swept=(lambda: landed.append(1)) if landed is not None else None,
    )


PATHS = [f"/tree-{n:03}" for n in range(200)]


class TestMoreTreesThanOneBudgetCovers:
    """200 paths, a budget that covers 20: the state 228 of 246 trees were stuck in on 2026-12-28."""

    def test_every_path_gets_an_answer(self):
        clock, queued = FakeClock(), []
        budgeted = Budgeted(clock, reach=20)
        tier = large(clock, budgeted, queued)
        tier.read(PATHS)
        queued.pop()()
        answers = tier.read(PATHS)
        assert [path for path, dirty in answers.items() if dirty is None] == []
        # Ten passes, each path once: none was read twice while another waited.
        assert [path for read in budgeted.passes for path in read] == PATHS

    def test_separate_inline_sweeps_carry_on_too(self):
        # The harbor runner's door: a pass here, the rest handed to the background, which may be slow to start.
        clock, queued, landed = FakeClock(), [], []
        budgeted = Budgeted(clock, reach=20)
        tier = large(clock, budgeted, queued, landed)
        first = tier.sweep_if_due(PATHS)
        assert sum(dirty is not None for dirty in first.values()) == 20
        assert len(queued) == 1  # the other 180 did not wait for the next poll
        queued.pop()()
        assert None not in tier.read(PATHS).values()
        assert len(landed) == 9  # each background pass drops the harbor's document

    def test_an_answer_is_kept_until_its_tree_is_read_again(self):
        clock, queued = FakeClock(), []
        budgeted = Budgeted(clock, reach=20)
        tier = large(clock, budgeted, queued)
        tier.read(PATHS)
        queued.pop()()
        budgeted.dirty = set(PATHS)
        clock.advance(10.0 * REST_FACTOR)  # 10 s a pass
        tier.read(PATHS)
        queued.pop()()
        answers = tier.read(PATHS)
        # One pass of 20 since: those say dirty now, and nothing else fell back to unknown.
        assert [path for path, dirty in answers.items() if dirty] == PATHS[:20]
        assert None not in answers.values()

    def test_the_oldest_answer_is_read_first(self):
        clock, queued = FakeClock(), []
        budgeted = Budgeted(clock, reach=20)
        tier = large(clock, budgeted, queued)
        tier.read(PATHS)
        queued.pop()()
        budgeted.passes.clear()
        for _ in range(10):
            clock.advance(10.0 * REST_FACTOR)  # 10 s a pass
            tier.read(PATHS)
            queued.pop()()
        assert [path for read in budgeted.passes for path in read] == PATHS

    def test_a_new_tree_goes_before_every_answered_one(self):
        clock, queued = FakeClock(), []
        budgeted = Budgeted(clock, reach=20)
        tier = large(clock, budgeted, queued)
        tier.read(PATHS)
        queued.pop()()
        assert tier.read([*PATHS, "/new"])["/new"] is None
        queued.pop()()
        assert budgeted.passes[-1][0] == "/new"

    def test_it_rests_in_proportion_to_what_a_pass_took(self):
        clock, queued = FakeClock(), []
        budgeted = Budgeted(clock, reach=20)  # 10 s a pass
        tier = large(clock, budgeted, queued)
        tier.read(PATHS)
        queued.pop()()
        clock.advance(10.0 * REST_FACTOR - 1.0)
        tier.read(PATHS)
        assert queued == []
        clock.advance(1.0)
        tier.read(PATHS)
        assert len(queued) == 1

    def test_ages_say_how_old_each_answer_is(self):
        clock, queued = FakeClock(), []
        tier = large(clock, Budgeted(clock, reach=1, seconds_each=3.0), queued)
        tier.read(["/a", "/b"])
        queued.pop()()
        clock.advance(4.0)
        assert tier.ages(["/a", "/b", "/never"]) == {"/a": 7.0, "/b": 4.0, "/never": None}

    def test_a_tree_git_stopped_listing_is_forgotten(self):
        clock, queued = FakeClock(), []
        tier = large(clock, Budgeted(clock, reach=20), queued)
        tier.read(["/a", "/b"])
        queued.pop()()
        clock.advance(20.0)
        tier.read(["/a"])
        queued.pop()()
        # Made again at the same path, it starts unknown.
        assert tier.read(["/a", "/b"]) == {"/a": False, "/b": None}


def test_an_edit_in_place_moves_no_stat_but_the_files_own(tmp_path):
    """Why no tree is skipped as unchanged (dirty.py): HEAD, the index and every directory read the same
    before and after an edit that `git status` reports."""

    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True, text=True).stdout

    git("init", "-q")
    (tmp_path / "src").mkdir()
    edited = tmp_path / "src" / "a.txt"
    edited.write_text("one\n")
    git("add", ".")
    git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "x")
    watched = [tmp_path, tmp_path / "src", tmp_path / ".git" / "HEAD", tmp_path / ".git" / "index"]
    before = [path.stat().st_mtime_ns for path in watched]
    with edited.open("a") as handle:
        handle.write("two\n")
    assert [path.stat().st_mtime_ns for path in watched] == before
    assert git("--no-optional-locks", "status", "--porcelain") == " M src/a.txt\n"


# -- GET /state on top of it ---------------------------------------------------

REPO = "/Users/someone/code/demo-app"
MANAGED = "/Users/someone/worktrees/demo-app"


def stanza(path, branch, prunable=False):
    return {
        "path": path,
        "branch": branch,
        "head": "abc",
        "detached": branch is None,
        "prunable": prunable,
        "prunable_reason": None,
        "locked": False,
    }


RECORDS = [
    stanza(REPO, "main"),
    stanza(f"{MANAGED}/feat-a", "feat/a"),
    stanza(f"{MANAGED}/feat-b", "feat/b"),
    stanza("/Users/someone/other-tool/worktrees/x/demo-app", "spike"),
    stanza(f"{MANAGED}/gone", "gone", prunable=True),
]


class FakeContext:
    start_dir = REPO

    def __init__(self) -> None:
        self.lines: list[str] = []

    def log(self, line: str) -> None:
        self.lines.append(line)


@pytest.fixture
def plugin(monkeypatch):
    from worktree.plugin import WorktreePlugin

    def no_spawn(command, timeout, **_kwargs):  # noqa: ARG001
        raise AssertionError(f"test spawned a subprocess: {command}")

    def no_inline_probe(*_a, **_k):
        raise AssertionError("/state probed a worktree on the request thread")

    calls = {"list": 0, "refs": 0, "sweeps": []}

    def listing(_root):
        calls["list"] += 1
        return [dict(r) for r in RECORDS]

    def refs(_root, base, **_kw):
        calls["refs"] += 1
        return (
            [
                {"branch": "feat/a", "ahead": 2, "behind": 5},
                {"branch": "feat/b", "ahead": 0, "behind": 1},
                {"branch": "gone", "ahead": 0, "behind": 9},
                {"branch": "main", "ahead": 0, "behind": 0},
            ],
            {"ahead_behind": True},
            None,
        )

    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("TLDRACK_WORKTREE_PATH", os.path.join(tmp, "prs.json"))
        monkeypatch.setenv("TLDRACK_PR_INDEX_PATH", os.path.join(tmp, "pr-index.json"))
        monkeypatch.setenv("WORKTREE_ROOT", os.path.dirname(MANAGED))
        monkeypatch.setattr("worktree.create.run_bounded", no_spawn)
        monkeypatch.setattr("worktree.plugin.list_worktrees", listing)
        monkeypatch.setattr("worktree.branches.sweep_refs", refs)
        monkeypatch.setattr(
            "worktree.branches.dirty_sweep",
            lambda paths, _b, **_kw: (calls["sweeps"].append(list(paths)), {p: p.endswith("feat-b") for p in paths})[1],
        )
        monkeypatch.setattr("worktree.pr.is_dirty", no_inline_probe)
        monkeypatch.setattr("worktree.pr.ahead_behind", no_inline_probe)
        plugin = WorktreePlugin(FakeContext())
        queued: list = []
        # `/state` also kicks the PR index's own refresh while it polls (`_maybe_refresh_prs`); that job is
        # counted apart, so `queued` stays the dirty tier's.
        pr_refreshes: list = []
        plugin._start_background = lambda target, name: (pr_refreshes if name == "worktree-prs" else queued).append(target)
        plugin.calls, plugin.queued, plugin.pr_refreshes = calls, queued, pr_refreshes
        yield plugin


def rows(body):
    return {row["branch"]: row for row in body["worktrees"]}


class TestStateRoute:
    def test_a_recompute_is_one_listing_and_one_for_each_ref(self, plugin):
        _status, body = plugin.handle_get("/state", {})
        assert plugin.calls["list"] == 1 and plugin.calls["refs"] == 1
        assert {b: (r["ahead"], r["behind"]) for b, r in rows(body).items()} == {
            "feat/a": (2, 5),
            "feat/b": (0, 1),
            "gone": (0, 9),
        }

    def test_dirty_is_unknown_until_the_background_sweep_lands(self, plugin):
        _status, body = plugin.handle_get("/state", {})
        assert [r["dirty"] for r in body["worktrees"]] == [None, None, None]
        assert plugin.calls["sweeps"] == [] and len(plugin.queued) == 1
        plugin.queued.pop()()
        _status, body = plugin.handle_get("/state", {})
        # A prunable tree has no directory to probe: unknown, never clean.
        assert {b: r["dirty"] for b, r in rows(body).items()} == {"feat/a": False, "feat/b": True, "gone": None}
        # The sweep landed inside the 4 s cache: no second listing was needed.
        assert plugin.calls["list"] == 1

    def test_one_sweep_covers_every_live_tree_so_the_harbor_shares_it(self, plugin):
        plugin.handle_get("/state", {})
        plugin.queued.pop()()
        assert plugin.calls["sweeps"] == [[r["path"] for r in RECORDS if not r["prunable"]]]

    def test_old_git_falls_back_to_a_per_branch_count(self, plugin, monkeypatch):
        monkeypatch.setattr(
            "worktree.branches.sweep_refs",
            lambda _root, _base, **_kw: ([{"branch": "feat/a", "ahead": None, "behind": None}], {"ahead_behind": False}, None),
        )
        counted = []
        monkeypatch.setattr("worktree.pr.ahead_behind", lambda path, _base: (counted.append(str(path)), (7, 1))[1])
        _status, body = plugin.handle_get("/state", {})
        # feat/a came back uncounted; feat/b and gone were not in the answer.
        assert rows(body)["feat/a"]["ahead"] == 7 and len(counted) == 3

    def test_the_cached_rows_are_never_mutated_by_the_overlay(self, plugin):
        plugin.handle_get("/state", {})
        cached_rows = plugin._cache[1]
        plugin.queued.pop()()
        plugin.handle_get("/state", {})
        assert all(row["dirty"] is None for row in cached_rows)


def test_state_advertises_the_permission_modes_the_host_can_start(plugin):
    # The LEAD reads this before it spawns a worker: an older plugin would drop `permission_mode`
    # and start the worker in the default mode.
    assert plugin.handle_get("/state", {})[1]["capabilities"]["permission_modes"] == []

    class Profiles:
        def permission_modes(self):
            return ["auto"]

        def permission_refusal(self, _profile_id, _mode, cli_bin=None):  # noqa: ARG002
            return None

    plugin._context.profiles = Profiles()
    plugin._invalidate()
    assert plugin.handle_get("/state", {})[1]["capabilities"]["permission_modes"] == ["auto"]


def test_state_advertises_create_base(plugin):
    # `launch.py --base` reads this before it creates anything: an older plugin
    # would ignore `base` and cut every lane from main.
    _status, body = plugin.handle_get("/state", {})
    # The other keys (`session_lineage`) are their own tests'; this one is `create_base`.
    assert body["capabilities"]["create_base"] is True
