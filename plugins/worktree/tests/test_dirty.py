"""The dirty tier (`worktree/dirty.py`) and `GET /state` on top of it.

`/state` used to run `git status` for every worktree on the request thread and
took 4–5 s a recompute; these pin that it never does again, and that the tier
it reads instead is single-flight, TTL'd and honest about what it has not seen.
"""

import os
import subprocess
import tempfile

import pytest

from worktree.branches import dirty_sweep
from worktree.dirty import CLEAN_SECONDS, LOOKED_SECONDS, QUIET_SECONDS, REST_FACTOR, SIGHTING_SECONDS, DirtyTier, git_used_at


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


class Yard:
    """Trees that a sweep reads, with sessions, git use and saves set by the test. One clock for everything."""

    def __init__(self, *paths: str, reach: int = 1_000, seconds_each: float = 0.2) -> None:
        self.clock, self.reach, self.seconds_each = FakeClock(), reach, seconds_each
        self.paths = list(paths)
        self.dirty: dict[str, bool | None] = dict.fromkeys(paths, False)
        #: Last used well before the test begins.
        self.used = dict.fromkeys(paths, self.wall() - 10 * QUIET_SECONDS)
        self.sessions: set[str] = set()
        self.seen: dict[str, float] | None = {}
        self.reads: list[str] = []
        self.queued: list = []
        self.tier = DirtyTier(
            sweep=lambda: self.sweep,
            ttl_seconds=20.0,
            budget_seconds=15.0,
            start_thread=self.queued.append,
            clock=self.clock,
            used_at=lambda path: self.used[path],
            wall=self.wall,
            seen_live=lambda _paths: self.look(),
        )

    def wall(self) -> float:
        return WALL + self.clock.now

    def look(self) -> dict[str, float] | None:
        if self.seen is not None:
            self.seen.update(dict.fromkeys(self.sessions, self.wall()))
        return None if self.seen is None else dict(self.seen)

    def sweep(self, paths, _budget):
        read = paths[: self.reach]
        self.reads += read
        self.clock.advance(self.seconds_each * len(read))
        return {path: self.dirty[path] for path in read}

    def poll(self) -> dict:
        """One `/state`: what it answers, before anything it sets off has run."""
        self.look()
        answer = self.tier.read(self.paths)
        while self.queued:
            self.queued.pop(0)()
        return answer

    def pass_time(self, seconds: float, step: float = 4.0) -> None:
        for _ in range(int(seconds / step)):
            self.clock.advance(step)
            self.poll()

    def settle(self) -> None:
        """Every tree read, and every quiet one put off for long enough that its clean answer has expired."""
        self.poll()
        self.pass_time(CLEAN_SECONDS + 200)
        self.reads.clear()


class TestAQuietTreeWaits:
    def test_only_the_trees_in_use_are_read(self):
        yard = Yard("/busy", "/a", "/b", "/c")
        yard.sessions = {"/busy"}
        yard.settle()
        yard.pass_time(600)
        assert set(yard.reads) == {"/busy"} and len(yard.reads) >= 20

    def test_a_tree_put_off_is_never_called_clean(self):
        yard = Yard("/a", "/b")
        yard.dirty["/b"] = True
        yard.settle()
        # A dirty answer stays: it can only hold a removal back.
        assert yard.poll() == {"/a": None, "/b": True}
        assert yard.tier.ages(["/a"]) == {"/a": None}

    def test_a_clean_answer_is_never_older_than_the_limit(self):
        yard = Yard("/busy", *(f"/{n}" for n in range(30)))
        yard.sessions = {"/busy"}
        for _ in range(500):
            yard.clock.advance(4.0)
            answer = yard.tier.read(yard.paths)
            ages = yard.tier.ages(yard.paths)
            assert all(ages[path] <= CLEAN_SECONDS + 4 for path, dirty in answer.items() if dirty is False)
            yard.poll()

    def test_it_is_asked_at_once_when_a_session_opens_in_it(self):
        yard = Yard("/busy", "/a", "/b")
        yard.sessions = {"/busy"}
        yard.settle()
        yard.clock.advance(21.0)
        yard.poll()  # a pass has just run: the tier rests
        yard.reads.clear()
        yard.dirty["/a"] = True
        yard.sessions.add("/a")
        yard.clock.advance(1.0)
        assert yard.poll()["/a"] is None
        assert yard.reads == ["/a"]
        assert yard.poll()["/a"] is True

    def test_and_at_once_too_while_its_answer_is_still_young(self):
        yard = Yard("/busy", *(f"/{n}" for n in range(100)))
        yard.sessions = {"/busy"}
        yard.poll()
        yard.pass_time(200)  # put off by now, in the long rest of a large repository, and still called clean
        assert yard.tier.ages(["/7"])["/7"] < CLEAN_SECONDS and yard.poll()["/7"] is False
        yard.reads.clear()
        yard.dirty["/7"] = True
        yard.sessions.add("/7")
        yard.poll()
        assert yard.reads[0] == "/7" and yard.poll()["/7"] is True

    def test_the_last_save_of_a_session_that_left_is_read(self):
        yard = Yard("/a")
        yard.sessions = {"/a"}
        yard.settle()
        yard.dirty["/a"] = True  # saved after the last read, then the session is closed
        yard.sessions.clear()
        yard.pass_time(CLEAN_SECONDS)
        assert yard.poll() == {"/a": True}
        yard.reads.clear()
        yard.pass_time(CLEAN_SECONDS)
        assert yard.reads == []

    def test_a_read_soon_after_the_last_sight_of_a_session_is_not_its_last(self):
        yard = Yard("/a")
        yard.sessions = {"/a"}
        yard.poll()
        yard.sessions.clear()
        yard.clock.advance(SIGHTING_SECONDS - 5)
        yard.poll()
        yard.dirty["/a"] = True  # it was still there, unseen, and saved once more
        yard.reads.clear()
        yard.pass_time(120)
        assert "/a" in yard.reads and yard.poll() == {"/a": True}

    def test_git_used_in_it_brings_it_back(self):
        yard = Yard("/a", "/b")
        yard.settle()
        yard.used["/a"] = yard.wall()
        yard.pass_time(24)
        assert yard.reads == ["/a"]
        yard.pass_time(60)
        assert set(yard.reads) == {"/a"} and len(yard.reads) > 1

    def test_looking_at_every_tree_asks_them_all_without_the_rest(self):
        yard = Yard("/busy", *(f"/{n}" for n in range(20)), reach=8)
        yard.sessions = {"/busy"}
        yard.settle()
        yard.dirty["/7"] = True
        first = yard.tier.sweep_if_due(yard.paths)
        assert all(first[path] is None for path in yard.paths[1:] if path not in yard.reads)
        while yard.queued:
            yard.queued.pop(0)()
        answers = yard.tier.read(yard.paths)
        assert {path for path, dirty in answers.items() if dirty} == {"/7"} and None not in answers.values()

    def test_while_somebody_looks_no_tree_is_put_off(self):
        yard = Yard("/a", "/b")
        yard.settle()
        for _ in range(300):
            yard.clock.advance(4.0)
            yard.tier.sweep_if_due(yard.paths)
        assert yard.reads.count("/a") == yard.reads.count("/b") >= 50
        yard.pass_time(LOOKED_SECONDS + 40)
        yard.reads.clear()
        yard.pass_time(400)
        assert yard.reads == []

    @pytest.mark.parametrize("why", ["the host cannot say", "git could not answer", "its git directory cannot be read"])
    def test_a_tree_nobody_can_vouch_for_is_read_in_turn(self, why):
        yard = Yard("/a")
        if why == "the host cannot say":
            yard.seen = None
        elif why == "git could not answer":
            yard.dirty["/a"] = None
        else:
            yard.used["/a"] = 0.0
        yard.settle()
        yard.pass_time(200)
        assert len(yard.reads) >= 5

    def test_the_trees_in_use_are_read_no_less_often_for_it(self):
        def beats(seen: dict | None) -> int:
            yard = Yard("/busy", *(f"/{n}" for n in range(40)))
            yard.sessions, yard.seen = {"/busy"}, seen
            yard.settle()
            yard.pass_time(1_200)
            return yard.reads.count("/busy")

        # And no more often either: the reads of the quiet trees are saved, not spent.
        assert abs(beats({}) - beats(None)) <= 1

    def test_an_answer_read_elsewhere_is_the_tiers_too(self):
        yard = Yard("/a")
        yard.settle()
        answered = yard.tier.asking("/a")
        answered(None)
        assert yard.poll() == {"/a": None}
        answered(True)
        assert yard.poll() == {"/a": True} and yard.reads == []

    def test_a_pass_that_began_before_it_does_not_undo_it(self):
        yard = Yard("/a", "/b")
        yard.settle()
        plain = yard.sweep

        def meanwhile(paths, budget):
            found = plain(paths, budget)
            yard.tier.asking("/a")(True)
            return found

        yard.sweep = meanwhile
        assert yard.tier.sweep_if_due(yard.paths) == {"/a": True, "/b": False}


class TestOneTreeAsksForItself:
    """A new tree, or a session in one that was left out, had every tree read again long before the look was due."""

    def rested_yard(self) -> Yard:
        """100 trees in use, all read 60 s ago (20 s a look), so each could be read again and the next look is 120 s away."""
        yard = Yard(*(f"/{n}" for n in range(100)))
        yard.used = dict.fromkeys(yard.paths, yard.wall())
        yard.poll()
        yard.clock.advance(60.0)
        yard.poll()
        assert yard.reads == yard.paths
        yard.reads.clear()
        return yard

    def add_tree(self, yard: Yard, path: str) -> None:
        yard.paths.append(path)
        yard.dirty[path], yard.used[path] = True, yard.wall()

    def test_a_new_tree_has_no_other_read(self):
        yard = self.rested_yard()
        self.add_tree(yard, "/new")
        assert yard.poll()["/new"] is None
        assert yard.reads == ["/new"]
        assert yard.poll()["/new"] is True

    def test_and_the_next_look_at_all_is_no_later_for_it(self):
        yard = self.rested_yard()
        self.add_tree(yard, "/new")
        yard.poll()
        yard.clock.advance(REST_FACTOR * 20.0 - 60.0)
        yard.poll()
        assert sorted(yard.reads) == sorted([*yard.paths, "/new"])  # the new one twice, every other once

    def test_and_no_sooner(self):
        yard = Yard(*(f"/{n}" for n in range(100)))
        yard.poll()
        self.add_tree(yard, "/new")  # just after the look, while every other answer is too young to be read again
        yard.poll()
        yard.reads.clear()
        yard.pass_time(REST_FACTOR * 20.0 - 8.0)  # it began this long a rest, and one tree's read is no reason for a short one
        assert yard.reads == []

    def test_a_session_in_a_tree_left_out_has_no_other_read(self):
        yard = Yard("/a", *(f"/{n}" for n in range(100)))
        yard.sessions = set(yard.paths[1:])
        yard.settle()
        yard.dirty["/a"] = True
        while not yard.reads:  # to the end of the next look
            yard.pass_time(4)
        yard.pass_time(60)
        yard.reads.clear()
        yard.sessions.add("/a")
        yard.poll()
        assert yard.reads == ["/a"] and yard.poll()["/a"] is True

    @pytest.mark.parametrize("what", ["a tree is made", "a session opens in a tree left out"])
    def test_what_comes_during_a_look_is_asked_when_it_lands(self, what):
        yard = Yard("/a", *(f"/{n}" for n in range(100)))
        yard.sessions = set(yard.paths[1:])
        yard.settle()
        during = "/new" if what == "a tree is made" else "/a"
        look = yard.sweep

        def interrupted(paths, budget):
            answer = look(paths, budget)
            if during == "/new":
                self.add_tree(yard, during)
            else:
                yard.sessions.add(during)
                yard.dirty[during] = True
            yard.sweep = look
            return answer

        yard.sweep = interrupted
        while not yard.reads:
            yard.pass_time(4)
        yard.pass_time(4)
        assert yard.reads.count(during) == 1 and len(yard.reads) == 101
        assert yard.poll()[during] is True

    def test_a_commit_during_a_look_has_its_tree_read_first_in_the_next(self):
        yard = self.rested_yard()
        look = yard.sweep

        def interrupted(paths, budget):
            answer = look(paths, budget)
            yard.used["/42"] = yard.wall()
            yard.dirty["/42"] = True
            yard.sweep = look
            return answer

        yard.sweep = interrupted
        yard.clock.advance(REST_FACTOR * 20.0)
        yard.poll()
        assert yard.poll()["/42"] is False
        yard.reads.clear()
        yard.clock.advance(REST_FACTOR * 20.0)
        yard.poll()
        assert "/42" in yard.reads[:2] and yard.poll()["/42"] is True


class TestAgainstGit:
    """The tier over real trees and the real sweep: whoever needs a quiet tree hears what `git status` says now."""

    CHANGES = {
        "saved in place": lambda tree: (tree / "src/a.txt").open("a").write("more\n"),
        "a new file": lambda tree: (tree / "src/new.txt").write_text("new\n"),
        "removed": lambda tree: (tree / "src/a.txt").unlink(),
        "renamed": lambda tree: (tree / "src/a.txt").rename(tree / "src/b.txt"),
        "an ignored file": lambda tree: (tree / "x.log").write_text("noise\n"),
        "nothing": lambda _tree: None,
    }

    @pytest.fixture
    def tree(self, tmp_path):
        def git(*args: str) -> str:
            return subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True, text=True).stdout

        git("init", "-q")
        (tmp_path / "src").mkdir()
        (tmp_path / "src/a.txt").write_text("one\n")
        (tmp_path / ".gitignore").write_text("*.log\n")
        git("add", ".")
        git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "x")
        return tmp_path, lambda: bool(git("--no-optional-locks", "status", "--porcelain").strip())

    @pytest.mark.parametrize("opened_by", ["a session", "a look at every tree"])
    @pytest.mark.parametrize("change", CHANGES)
    def test_a_change_nobody_saw_is_found_when_the_tree_is_needed(self, tree, change, opened_by):
        path, says = str(tree[0]), tree[1]
        clock, seen, queued, reads = FakeClock(), {}, [], []
        start = git_used_at(path) + 10 * QUIET_SECONDS
        tier = DirtyTier(
            sweep=lambda: lambda paths, budget: (reads.append(paths), dirty_sweep(paths, budget))[1],
            ttl_seconds=20.0,
            budget_seconds=15.0,
            start_thread=queued.append,
            clock=clock,
            wall=lambda: start + clock.now,
            seen_live=lambda _paths: seen,
        )

        def poll() -> bool | None:
            tier.read([path])
            while queued:
                queued.pop(0)()
            return tier.read([path])[path]

        assert poll() is False
        clock.advance(CLEAN_SECONDS)
        assert poll() is None and len(reads) == 1
        self.CHANGES[change](tree[0])
        assert poll() is None  # nothing tells the tier, and it does not claim to know
        if opened_by == "a session":
            seen[path] = start + clock.now
            assert poll() is says()
        else:
            assert tier.sweep_if_due([path])[path] is says()
        assert says() is (change not in ("an ignored file", "nothing"))


def test_an_edit_in_place_moves_no_stat_but_the_files_own(tmp_path):
    """Why no tree is taken for unchanged (dirty.py): HEAD, the index and every directory read the same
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


class TestAQuietTreeInThePlugin:
    """The rule of `dirty.py` § A quiet tree waits, through the routes the rack asks."""

    FEAT_A, FEAT_B = f"{MANAGED}/feat-a", f"{MANAGED}/feat-b"

    @pytest.fixture
    def quiet(self, plugin, monkeypatch):
        """A host that says where the sessions are, trees git left alone for hours, and every clean answer expired."""

        class TreeUse:
            seen: dict[str, float] = {}

            def seen_live(self, _paths):
                return dict(self.seen)

        clock = FakeClock()
        plugin._clock = clock
        plugin._dirty._used_at = lambda _path: WALL
        plugin._dirty._wall = lambda: WALL + 10 * QUIET_SECONDS + clock.now
        plugin._context.tree_use = TreeUse()
        self.poll(plugin)
        clock.advance(CLEAN_SECONDS + 1)
        self.poll(plugin)
        plugin.calls["sweeps"].clear()
        return plugin

    @staticmethod
    def poll(plugin) -> dict:
        _status, body = plugin.handle_get("/state", {})
        while plugin.queued:
            plugin.queued.pop(0)()
        return {branch: row["dirty"] for branch, row in rows(body).items()}

    def test_state_calls_it_unknown_and_not_clean(self, quiet):
        assert self.poll(quiet) == {"feat/a": None, "feat/b": True, "gone": None}
        _status, body = quiet.handle_get("/state", {})
        assert {tree["branch"]: tree["dirty"] for tree in body["worktree_trees"]}["feat/a"] is None
        assert quiet.calls["sweeps"] == []

    def test_the_main_checkout_is_never_put_off(self, quiet):
        quiet._clock.advance(200.0)
        self.poll(quiet)
        assert quiet.calls["sweeps"] == [[REPO]]

    def test_neither_is_a_tree_somebody_stands_in(self, quiet):
        quiet._occupants = {self.FEAT_A: ["zsh"], self.FEAT_B: []}
        quiet._clock.advance(200.0)
        self.poll(quiet)
        assert {path for sweep in quiet.calls["sweeps"] for path in sweep} == {REPO, self.FEAT_A}

    def test_a_session_in_it_asks_git_at_once(self, quiet):
        quiet._context.tree_use.seen = {self.FEAT_A: quiet._dirty._wall()}
        self.poll(quiet)
        assert quiet.calls["sweeps"][0][0] == self.FEAT_A
        assert self.poll(quiet)["feat/a"] is False

    def test_opening_its_changes_answers_for_it(self, quiet, monkeypatch):
        monkeypatch.setattr("worktree.changes.collect", lambda _path: ([{"path": "x", "kind": "untracked"}], {}, None))
        assert quiet.handle_get("/changes", {"branch": ["feat/a"]})[0] == 200
        assert self.poll(quiet)["feat/a"] is True

    def test_changes_that_git_cannot_read_answer_nothing(self, quiet, monkeypatch):
        monkeypatch.setattr("worktree.changes.collect", lambda _path: ([], {}, "git status failed"))
        assert quiet.handle_get("/changes", {"branch": ["feat/a"]})[0] == 502
        assert self.poll(quiet)["feat/a"] is None

    @pytest.mark.parametrize("host", ["no tree_use", "a tree_use that only cleans up", "no recent snapshot"])
    def test_a_host_that_cannot_say_has_every_tree_read(self, quiet, host):
        quiet._context.tree_use = {
            "no tree_use": None,
            "a tree_use that only cleans up": lambda _repo, _trees: {},
            "no recent snapshot": type("Silent", (), {"seen_live": lambda _self, _paths: None})(),
        }[host]
        quiet._clock.advance(200.0)
        self.poll(quiet)
        assert {path for sweep in quiet.calls["sweeps"] for path in sweep} >= {REPO, self.FEAT_A, self.FEAT_B}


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
