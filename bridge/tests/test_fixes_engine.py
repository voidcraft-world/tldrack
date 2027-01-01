"""The fix jobs' engine (fixes/engine.py): jobs start in turn and never more than the limit, a bridge that is killed at any
moment starts no job twice and loses none, only a session that is not there ends a job, a job that cannot start says why, and
CLOSE SESSIONS closes only what is idle. And how a job gets its worktree (fixes/worktrees.py), and the bridge's half."""

from __future__ import annotations

import io
import json
import subprocess
import threading
from pathlib import Path

import pytest
from test_findings import agent, report
from test_fixes_store import BOX, PULL, lineage_of, moves, problems, queued, refusal, store_at
from test_playbook_engine import Killed, bridge  # noqa: F401 — a fixture
from test_shared_memory import Clock

from tldrack import session_engine
from tldrack.features import SHARED_MEMORY
from tldrack.findings import FindingDecision, FindingLink, FindingObserver, FindingProducer, FindingStore, read_request
from tldrack.fixes import worktrees as fix_worktrees
from tldrack.fixes.engine import FIRST_LINE, RETRY_SECONDS, FixEngine, Rack, wire_job
from tldrack.fixes.landed import CLOSED, ELSEWHERE, LANDED, LAST_PAUSE, OPEN, Answer, unknown
from tldrack.fixes.store import Asked, FixStore, StoredJob
from tldrack.fixes.worktrees import Start, Worktrees, session_name
from tldrack.lead.subscription import SubscriptionGate
from tldrack.origin_tip import fetched_tip
from tldrack.pane_typist import FIRST_BRIEF_KIND, RACK_TAGS
from tldrack.profiles import ProfileRegistry
from tldrack.rack_db import RackDb
from tldrack.session_engine import START_GRACE_SECONDS, LiveSession


class World:
    """What outlives a bridge: the clock, the disk, tmux, the accounts and the lines that wait to be typed."""

    def __init__(self, path: Path) -> None:
        self.path, self.clock = path, Clock()
        self.live: dict[str, LiveSession] = {}
        self.starts: list[Start] = []
        self.lines: list[tuple[str, str]] = []
        self.being_made: dict[str, str] = {}
        self.served: list[str] | None = [BOX]
        self.profile: str | None = "claude-1"
        self.on = self.readable = self.at_once = True
        self.refuses: list[str] = []
        self.kill_at: str | None = None
        self.before_start = lambda: None
        self.before_close = lambda: None
        self.github: dict[str, Answer] = {}
        self.looked: list[list[str]] = []
        self.asked, self.closed, self.logged, self.bridges, self.changed = [], [], [], 0, 0
        self.bridge()

    def bridge(self) -> None:
        """A new bridge. The one before it took its half-made sessions with it."""
        self.being_made = {}
        self.store = store_at(self.path, prefix=str(self.bridges))
        self.bridges += 1
        rack = Rack(
            sessions=self.sessions,
            repositories=lambda: self.served,
            account=self.account,
            start=self.start,
            making=lambda job, _repository: self.being_made.get(job),
            tell=self.tell,
            untell=self.untell,
            close=self.close,
            pulls=self.became,
            on=lambda: self.on,
            changed=self.note_change,
            log=self.logged.append,
        )
        self.engine = FixEngine(self.store, rack, monotonic=self.clock)

    def note_change(self) -> None:
        self.changed += 1

    def sessions(self) -> dict[str, LiveSession] | None:
        self.asked.append("tmux")
        return dict(self.live) if self.readable else None

    def became(self, links) -> dict[str, Answer]:
        self.looked.append(sorted(links))
        return {link: self.github[link] for link in links}

    def account(self) -> str | None:
        self.asked.append("account")
        return self.profile

    def tell(self, session: str, lineage: str) -> None:
        if self.kill_at == "before the line":
            raise Killed
        self.lines.append((session, lineage))

    def untell(self, session: str) -> None:
        self.lines = [line for line in self.lines if line[0] != session]

    def start(self, start: Start) -> str | None:
        self.before_start()
        if self.kill_at == "before the start":
            raise Killed
        if self.refuses:
            return self.refuses.pop(0)
        self.starts.append(start)
        if self.kill_at == "while it is made":
            raise Killed
        if self.at_once:
            self.appears(start)
        else:
            self.being_made[start.job] = "creating"
        if self.kill_at == "after the start":
            raise Killed
        return None

    def appears(self, start: Start, state: str = "busy") -> None:
        self.being_made.pop(start.job, None)
        self.live[start.lineage["id"]] = LiveSession(session_name(start.job), state)

    def close(self, name: str, still) -> tuple[int, dict]:
        self.before_close()
        if not still():
            return 409, {"error": "another one"}
        self.closed.append(name)
        self.live = {lineage: one for lineage, one in self.live.items() if one.name != name}
        return 200, {"killed": True}

    # ── What agents and time do ──

    def job(self, job: str) -> StoredJob:
        return self.store.jobs([job])[job]

    def states(self, jobs: list[str]) -> list[str]:
        return [self.job(job)["state"] for job in jobs]

    def turns(self, job: str, state: str, **more) -> None:
        lineage = self.job(job)["lineage"]
        self.live[lineage] = self.live[lineage]._replace(state=state, **more)

    def closes_by_hand(self, job: str) -> None:
        del self.live[self.job(job)["lineage"]]

    def advance(self, seconds: float = 0) -> None:
        self.clock.now += seconds
        self.engine.advance()

    def killed(self, at: str) -> None:
        self.kill_at = at
        with pytest.raises(Killed):
            self.engine.advance()
        self.kill_at = None
        self.bridge()


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path / "rack.sqlite")


# ── In turn ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_six_queued_jobs_start_three_at_a_time_and_the_oldest_first(world):
    jobs = queued(world.store, world.path, 6)
    world.advance()
    world.advance()
    assert [start.job for start in world.starts] == jobs[:3]
    assert world.states(jobs) == ["working"] * 3 + ["queued"] * 3
    assert [world.job(job)["held"] for job in jobs] == [None] * 6  # the others only wait for their turn
    world.store.ready(world.job(jobs[1])["lineage"], "wt", PULL)
    world.advance()
    world.store.cannot(world.job(jobs[0])["lineage"], "It is on purpose")
    world.closes_by_hand(jobs[2])
    world.advance()
    world.advance()
    assert [start.job for start in world.starts] == jobs
    assert world.states(jobs) == ["cannot", "ready", "ended"] + ["working"] * 3


def test_a_start_names_the_job_and_nothing_of_its_problem(world):
    (job,) = queued(world.store, world.path)
    world.advance()
    lineage = world.job(job)["lineage"]
    assert world.starts == [Start(job, BOX, "claude-1", {"id": lineage, "purpose": "fix"})]
    assert world.lines == [(session_name(job), lineage)]
    assert FIRST_LINE.startswith(RACK_TAGS) and "`tldrack fix brief`" in FIRST_LINE and "\n" not in FIRST_LINE


def test_an_idle_session_that_has_said_nothing_still_works(world):
    jobs = queued(world.store, world.path, 4)
    world.advance()
    for job in jobs[:3]:
        world.turns(job, "free", prompted=True)
    world.advance(24 * 3600)
    assert world.states(jobs) == ["working"] * 3 + ["queued"] and len(world.starts) == 3


def test_a_pane_that_is_held_open_after_its_agent_ended_is_no_session(world):
    (job,) = queued(world.store, world.path)
    world.advance()
    world.advance()
    world.turns(job, "free", ended=True)
    world.advance()
    assert world.states([job]) == ["ended"]


def test_a_limit_that_is_lowered_while_more_work_stops_nothing_and_starts_nothing(world):
    jobs = queued(world.store, world.path, 5)
    world.advance()
    world.store.set_limit(1)
    world.advance()
    assert world.states(jobs) == ["working"] * 3 + ["queued"] * 2
    for job in jobs[:2]:
        world.closes_by_hand(job)
    world.advance()
    assert len(world.starts) == 3
    world.closes_by_hand(jobs[2])
    world.advance()
    assert [start.job for start in world.starts] == jobs[:4]
    world.store.set_limit(2)
    world.advance()
    assert [start.job for start in world.starts] == jobs


# ── A job is started once ────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("at", ["before the line", "before the start", "while it is made"])
def test_a_bridge_killed_before_the_session_is_there_starts_the_job_again_and_once(world, at):
    first, second = queued(world.store, world.path, 2)
    world.store.set_limit(1)
    world.killed(at)
    before = len(world.starts)
    claimed = world.job(first)
    assert claimed["state"] == "starting"
    world.advance()
    world.advance(START_GRACE_SECONDS - 1)
    assert world.states([first, second]) == ["starting", "queued"] and len(world.starts) == before
    world.advance(1)
    world.advance()
    assert [start.job for start in world.starts[before:]] == [first] and world.states([first, second]) == ["working", "queued"]
    assert world.job(first)["lineage"] != claimed["lineage"]
    # Only the session that is there is told, and once.
    assert world.lines == [(session_name(first), world.job(first)["lineage"])]


def test_a_bridge_killed_once_the_session_is_there_finds_it(world):
    (job,) = queued(world.store, world.path)
    world.killed("after the start")
    world.advance()
    world.advance(START_GRACE_SECONDS * 3)
    assert world.states([job]) == ["working"] and len(world.starts) == 1 and len(world.lines) == 1


def test_a_session_that_comes_within_the_grace_is_the_jobs(world):
    (job,) = queued(world.store, world.path)
    world.killed("while it is made")
    world.advance()
    world.appears(world.starts[0])
    world.advance(START_GRACE_SECONDS * 2)
    assert world.states([job]) == ["working"] and len(world.starts) == 1


def test_a_tree_that_takes_long_is_waited_for(world):
    world.at_once = False
    (job,) = queued(world.store, world.path)
    world.advance()
    for _ in range(20):
        world.advance(START_GRACE_SECONDS)
    assert world.states([job]) == ["starting"] and len(world.starts) == 1
    world.appears(world.starts[0])
    world.advance()
    assert world.states([job]) == ["working"]


def test_a_start_that_failed_later_gives_the_job_back_and_says_so(world):
    world.at_once = False
    (job,) = queued(world.store, world.path)
    world.advance()
    world.being_made[job] = "error"
    world.advance()
    assert (world.job(job)["state"], world.job(job)["held"]) == ("queued", "failed") and world.lines == []
    world.advance(RETRY_SECONDS - 1)
    assert len(world.starts) == 1
    world.advance(1)
    assert len(world.starts) == 2 and world.job(job)["held"] is None


def test_an_error_that_says_nothing_of_the_session_is_settled_by_the_lineage(world):
    (job,) = queued(world.store, world.path)

    def breaks() -> None:
        raise OSError("zebra")

    world.before_start = breaks
    world.advance()
    world.before_start = lambda: None
    assert world.states([job]) == ["starting"] and world.logged == ["fixes: a session could not be started (OSError)"]
    world.advance()
    world.advance(START_GRACE_SECONDS)
    world.advance()
    assert world.states([job]) == ["working"] and len(world.starts) == 1


def test_two_bridges_look_at_once_and_each_job_starts_once(world):
    jobs = queued(world.store, world.path, 6)
    engines = [world.engine]
    world.bridge()
    engines.append(world.engine)
    gate = threading.Barrier(2)

    def look(engine: FixEngine) -> None:
        gate.wait(10)
        engine.advance()

    threads = [threading.Thread(target=look, args=(engine,)) for engine in engines]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert sorted(start.job for start in world.starts) == jobs[:3]


# ── Only what is known is decided ────────────────────────────────────────────────────────────────────────────────


def test_tmux_that_cannot_be_read_decides_nothing_and_starts_nothing(world):
    jobs = queued(world.store, world.path, 4)
    world.advance()
    world.advance()
    world.live = {}
    world.readable = False
    world.advance(START_GRACE_SECONDS * 5)
    assert world.states(jobs) == ["working"] * 3 + ["queued"] and len(world.starts) == 3
    world.readable = True
    world.advance()
    assert world.states(jobs) == ["ended"] * 3 + ["starting"]


def test_the_time_that_tmux_could_not_be_read_is_not_time_that_a_session_was_missing(world):
    (job,) = queued(world.store, world.path)
    world.killed("while it is made")
    world.readable = False
    world.advance()
    world.advance(START_GRACE_SECONDS * 5)
    world.readable = True
    world.advance()
    assert world.states([job]) == ["starting"]


def test_with_no_job_to_settle_or_with_the_switch_off_nothing_is_asked(world):
    world.advance()
    assert world.asked == [] and world.engine._open is False
    queued(world.store, world.path)
    world.on = False
    world.advance()
    assert world.asked == [] and world.starts == []


# ── What holds a job ─────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("missing, held", [("profile", "no_account"), ("served", "no_worktrees")])
def test_with_no_account_or_no_plugin_every_job_waits_says_so_and_is_tried_again_after_a_pause(world, missing, held):
    there = getattr(world, missing)
    setattr(world, missing, None)
    jobs = queued(world.store, world.path, 3)
    world.advance()
    assert [world.job(job)["held"] for job in jobs] == [held] * 3 and world.asked.count("account") <= 1
    setattr(world, missing, there)
    world.advance(RETRY_SECONDS - 1)
    assert world.starts == []
    world.advance(1)
    assert len(world.starts) == 3 and [world.job(job)["held"] for job in jobs] == [None] * 3


def test_a_new_bridge_tries_at_once_and_a_hold_is_written_only_when_it_changes(world):
    world.profile = None
    (job,) = queued(world.store, world.path)
    world.advance()
    changed = world.changed
    world.advance(1)
    assert world.changed == changed == 1
    world.profile = "claude-1"
    world.bridge()
    assert world.job(job)["held"] == "no_account"
    world.advance()
    assert len(world.starts) == 1


def test_a_repository_that_is_not_served_holds_its_own_job_alone(world):
    first, second = problems(world.path, 2)
    asked = [Asked(first, 1, "tide-table-4567cdef"), Asked(second, 1, BOX)]
    held, starts = (one.job["id"] for one in world.store.start("press-000001", asked, [BOX, "tide-table-4567cdef"]).subjects)
    world.advance()
    assert world.job(held)["held"] == "not_served" and [start.job for start in world.starts] == [starts]


@pytest.mark.parametrize("held, others", [("failed", 1), ("no_worktrees", 0)])
def test_a_start_that_is_refused_gives_the_job_back_in_its_place(world, held, others):
    first, second = queued(world.store, world.path, 2)
    world.refuses = [held]
    world.advance()
    assert (world.job(first)["state"], world.job(first)["held"]) == ("queued", held)
    assert [start.job for start in world.starts] == [second][:others]
    world.advance(RETRY_SECONDS)
    assert {start.job for start in world.starts} == {first, second}


# ── A problem that is only in a pull request ────────────────────────────────────────────────────────────────────

ITS_PULL, OTHER_PULL = (f"https://github.com/sample-org/recipe-box/pull/{number}" for number in (690, 691))


def reviewer(pull: str | None = ITS_PULL, audit: str = "audit-000000000690") -> FindingProducer:
    observer, turn = FindingObserver("reviewer", audit, "Reviewer (opus)"), pull and f"pr-{pull.rpartition('/')[2]}"
    return FindingProducer(observer, lineage_of(0xB), "rs-dev-b", turn=turn, revision="c" * 40, pull=pull)


def fix_of(world: World, *reporters: FindingProducer, press: str = "press-000009") -> tuple[str, str]:
    """FIX on one problem that each of these reported. The finding and the job."""
    store = FindingStore(RackDb(world.path), clock=world.clock)
    found = store.capture(report(f"{press}.first"), reporters[0]).id
    for number, again in enumerate(reporters[1:]):
        store.capture(report(f"{press}.again-{number}", repeats=found), again)
    (one,) = world.store.start(press, [Asked(found, len(reporters), BOX)], [BOX]).subjects
    assert one.job is not None
    return found, one.job["id"]


def looks(world: World, seconds: float = 0) -> None:
    """A pass of each thread: the engine says which pull requests it waits for, GitHub is asked, and the engine reads that."""
    world.advance(seconds)
    world.engine.pulls.advance()
    world.engine.advance()


def held(world: World, job: str) -> tuple[str, str | None]:
    return world.job(job)["state"], world.job(job)["held"]


def test_a_job_waits_while_its_pull_request_is_open_and_starts_once_that_landed(world):
    world.github = {ITS_PULL: OPEN}
    _found, job = fix_of(world, reviewer())
    others = queued(world.store, world.path, 2)
    world.advance()
    assert (
        held(world, job) == ("queued", "pull_unknown") and [start.job for start in world.starts] == others
    )  # the older one holds up none
    looks(world)
    assert held(world, job) == ("queued", "pull_open")
    world.github[ITS_PULL] = LANDED
    looks(world, LAST_PAUSE)
    assert [start.job for start in world.starts] == [*others, job] and world.starts[-1].repository == BOX
    looks(world, LAST_PAUSE)
    assert world.job(job)["state"] == "working" and len(world.looked) == 2  # nothing waits for it any more


def test_a_job_whose_pull_request_was_closed_never_starts_until_that_is_opened_again_and_lands(world):
    world.github = {ITS_PULL: CLOSED}
    _found, job = fix_of(world, reviewer())
    for _ in range(5):
        looks(world, LAST_PAUSE)
    assert held(world, job) == ("queued", "pull_closed") and world.starts == []
    for now, said in ((OPEN, "pull_open"), (LANDED, None)):
        world.github[ITS_PULL] = now
        looks(world, LAST_PAUSE)
        assert world.job(job)["held"] == said
    assert len(world.starts) == 1


def test_it_says_what_it_waits_for_also_when_it_is_nobodys_turn_and_no_account_is_there(world):
    world.store.set_limit(1)
    busy, behind = queued(world.store, world.path, 2)
    world.advance()
    world.github, world.profile = {ITS_PULL: OPEN}, None
    _found, job = fix_of(world, reviewer())
    looks(world)
    assert held(world, job) == ("queued", "pull_open") and held(world, behind) == ("queued", None)
    world.closes_by_hand(busy)
    looks(world)
    assert held(world, job) == ("queued", "pull_open") and held(world, behind) == ("queued", "no_account")


@pytest.mark.parametrize("decision", ["dismiss", "resolve", "defer"])
def test_a_problem_that_was_decided_while_its_job_waited_gets_no_session(world, decision):
    world.github = {ITS_PULL: OPEN}
    found, job = fix_of(world, reviewer())
    looks(world)
    FindingStore(RackDb(world.path)).decide_problem(FindingDecision(decision, found, 1, reason="It is on purpose"))
    changed = world.changed
    looks(world)
    assert world.job(job)["state"] == "stopped"
    assert world.changed == changed + 1  # the open pages are told
    world.github[ITS_PULL] = LANDED
    looks(world, LAST_PAUSE)
    assert world.starts == [] and len(world.looked) == 1


@pytest.mark.parametrize("fails", ["the plugin says so", "the bridge was killed"])
def test_later_while_a_session_is_made_that_never_comes_starts_no_second_one(world, fails):
    world.at_once = False
    found, job = fix_of(world, agent(lineage_of(0xA), "rs-dev-a"))
    world.advance()
    world.clock.now += 1
    FindingStore(RackDb(world.path), clock=world.clock).transition(FindingDecision("defer", found, 1, reason="Later"))
    assert world.store.decided(found) == 0 and world.job(job)["state"] == "starting"  # one that has started is left to STOP
    if fails == "the plugin says so":
        world.being_made[job] = "error"
    else:
        world.bridge()
        world.advance()
    world.advance(START_GRACE_SECONDS)
    assert held(world, job) == ("stopped", None) and world.lines == []
    world.advance(RETRY_SECONDS)
    world.advance(RETRY_SECONDS)
    assert len(world.starts) == 1


@pytest.mark.parametrize(
    "reporters",
    [
        [reviewer(), agent(lineage_of(0xA), "rs-dev-a")],
        [agent(lineage_of(0xA), "rs-dev-a"), reviewer()],
        [reviewer(None)],
        [reviewer(), reviewer(None, "audit-000000000691")],
    ],
    ids=["an agent saw it too", "an agent saw it first", "a reviewer of a session's work", "both kinds of a review"],
)
def test_a_problem_that_was_seen_anywhere_else_waits_for_nothing(world, reporters):
    _found, job = fix_of(world, *reporters)
    looks(world)
    assert [start.job for start in world.starts] == [job] and world.looked == []


def test_a_report_from_elsewhere_lets_a_job_go_that_waited(world):
    world.github = {ITS_PULL: OPEN}
    found, job = fix_of(world, reviewer())
    looks(world)
    FindingStore(RackDb(world.path)).capture(report("sub-label-09", repeats=found), agent(lineage_of(0xA), "rs-dev-a"))
    world.advance()
    assert [start.job for start in world.starts] == [job]


SPENT, GONE = unknown("failed"), unknown("not_readable")


@pytest.mark.parametrize(
    "first, second, said",
    [
        (LANDED, OPEN, "starts"),
        (CLOSED, LANDED, "starts"),
        (OPEN, CLOSED, "pull_open"),
        (OPEN, GONE, "pull_open"),
        (CLOSED, CLOSED, "pull_closed"),
        (ELSEWHERE, LANDED, "starts"),
        (ELSEWHERE, OPEN, "pull_open"),
        (CLOSED, ELSEWHERE, "pull_elsewhere"),
        (ELSEWHERE, GONE, "pull_elsewhere"),
        (ELSEWHERE, SPENT, "pull_unknown"),
        (CLOSED, SPENT, "pull_unknown"),
        (GONE, SPENT, "pull_unknown"),
        (CLOSED, GONE, "starts"),
    ],
)
def test_a_problem_of_two_pull_requests_starts_when_any_of_them_landed(world, first, second, said):
    world.github = {ITS_PULL: first, OTHER_PULL: second}
    _found, job = fix_of(world, reviewer(), reviewer(OTHER_PULL, "audit-000000000691"))
    looks(world)
    assert world.looked == [[ITS_PULL, OTHER_PULL]]  # one read
    assert len(world.starts) == (said == "starts") and (said == "starts" or held(world, job) == ("queued", said))


@pytest.mark.parametrize("reason", ["no_gh", "signed_out", "not_readable", "not_github"])
def test_where_github_can_never_be_asked_the_job_starts(world, reason):
    world.github = {ITS_PULL: unknown(reason)}
    fix_of(world, reviewer())
    looks(world)
    assert len(world.starts) == 1


@pytest.mark.parametrize("reason", ["no_gh", "signed_out", "not_readable"])
def test_a_job_that_github_never_said_anything_of_is_not_kept_by_that(world, reason):
    world.github = {ITS_PULL: unknown("failed")}
    _found, job = fix_of(world, reviewer())
    for _ in range(3):
        looks(world, LAST_PAUSE)
    world.bridge()
    looks(world)
    assert held(world, job) == ("queued", "pull_unknown") and world.starts == []
    world.github[ITS_PULL] = unknown(reason)
    looks(world, LAST_PAUSE)
    assert [start.job for start in world.starts] == [job]


def test_a_job_that_github_never_said_anything_of_can_be_started_now(world):
    world.github = {ITS_PULL: unknown("later")}
    _found, job = fix_of(world, reviewer())
    looks(world)
    assert held(world, job) == ("queued", "pull_unknown") and world.store.start_now(job)["held"] is None
    looks(world)
    assert [start.job for start in world.starts] == [job]


@pytest.mark.parametrize("reason", ["later", "too_slow", "failed"])
def test_an_answer_that_did_not_come_is_told_as_what_was_said_before(world, reason):
    world.github = {ITS_PULL: unknown(reason)}
    _found, job = fix_of(world, reviewer())
    looks(world)
    assert held(world, job) == ("queued", "pull_unknown")
    for known, said in (
        (CLOSED, "pull_closed"),
        (unknown(reason), "pull_closed"),
        (OPEN, "pull_open"),
        (unknown(reason), "pull_open"),
    ):
        world.github[ITS_PULL] = known
        looks(world, LAST_PAUSE)
        assert held(world, job) == ("queued", said)
    world.bridge()
    looks(world)
    assert held(world, job) == ("queued", "pull_open") and world.starts == []


@pytest.mark.parametrize("reason", ["no_gh", "signed_out", "not_readable"])
@pytest.mark.parametrize("known, said", [(OPEN, "pull_open"), (CLOSED, "pull_closed"), (ELSEWHERE, "pull_elsewhere")])
def test_github_that_cannot_be_asked_any_more_lets_no_job_go_that_it_held(world, reason, known, said):
    world.github = {ITS_PULL: known}
    _found, job = fix_of(world, reviewer())
    looks(world)
    world.github[ITS_PULL] = unknown(reason)
    looks(world, LAST_PAUSE)
    _again, later = fix_of(world, reviewer(), press="press-000010")
    looks(world, LAST_PAUSE)
    assert held(world, job) == held(world, later) == ("queued", said)  # also one that was pressed since
    world.bridge()
    looks(world)
    looks(world, LAST_PAUSE)
    assert held(world, job) == held(world, later) == ("queued", said) and world.starts == []
    world.github[ITS_PULL] = LANDED
    looks(world, LAST_PAUSE)
    assert [start.job for start in world.starts] == [job, later]


def resolved(world: World, finding: str, rev: int) -> None:
    store = FindingStore(RackDb(world.path), clock=world.clock)
    store.transition(FindingDecision("resolve", finding, rev, reason="It was fixed"))


@pytest.mark.parametrize("how", ["repeated", "grouped", "reopened"])
def test_a_problem_that_came_back_in_another_pull_request_waits_for_that_one(world, how):
    store, other = FindingStore(RackDb(world.path), clock=world.clock), reviewer(OTHER_PULL, "audit-000000000691")
    found = store.capture(report("sub-label-01"), reviewer()).id
    store.capture(report("sub-label-02", repeats=found), agent(lineage_of(0xA), "rs-dev-a"))
    world.clock.now += 60
    resolved(world, found, 2)
    world.clock.now += 60
    if how == "grouped":
        again = store.capture(report("sub-label-03"), other).id
        store.link(FindingLink(again, 1, "repeat", found))
    else:
        store.capture(report("sub-label-03", repeats=found), other)
    if how == "reopened":
        world.clock.now += 60
        store.transition(FindingDecision("reopen", found, 4, reason="It is back"))
    rev = store.detail(read_request(f"id={found}")).finding.rev
    world.github = {ITS_PULL: LANDED, OTHER_PULL: OPEN}
    (one,) = world.store.start("press-000009", [Asked(found, rev, BOX)], [BOX]).subjects
    assert one.job is not None
    looks(world)
    assert held(world, one.job["id"]) == ("queued", "pull_open") and world.starts == []
    assert world.looked == [[OTHER_PULL]]
    world.github[OTHER_PULL] = LANDED
    looks(world, LAST_PAUSE)
    assert len(world.starts) == 1


def pressed(world: World, found: str) -> str:
    """FIX on this problem as it stands now. The job."""
    finding = FindingStore(RackDb(world.path)).detail(read_request(f"id={found}")).finding
    assert finding is not None
    (one,) = world.store.start("press-000009", [Asked(found, finding.rev, BOX)], [BOX]).subjects
    assert one.job is not None
    return one.job["id"]


@pytest.mark.parametrize("how", ["repeated", "grouped"])
@pytest.mark.parametrize("first", [agent(lineage_of(0xA), "rs-dev-a"), reviewer()], ids=["a session", "a landed pull request"])
@pytest.mark.parametrize("when", ["before FIX", "while the job waits"])
def test_a_problem_whose_fix_was_wrong_waits_for_no_pull_request_that_has_it_too(world, first, how, when):
    store, other = FindingStore(RackDb(world.path), clock=world.clock), reviewer(OTHER_PULL, "audit-000000000691")
    world.github, world.profile = {ITS_PULL: LANDED, OTHER_PULL: OPEN}, None
    found = store.capture(report("sub-label-01"), first).id
    world.clock.now += 60
    resolved(world, found, 1)
    world.clock.now += 60
    store.transition(FindingDecision("reopen", found, 2, reason="The fix was wrong"))
    world.clock.now += 60
    job = pressed(world, found) if when == "while the job waits" else None
    looks(world)
    if how == "grouped":
        again = store.capture(report("sub-label-02"), other).id
        store.link(FindingLink(again, 1, "repeat", found))
    else:
        store.capture(report("sub-label-02", repeats=found), other)
    job = job or pressed(world, found)
    world.profile = "claude-1"
    looks(world, LAST_PAUSE)
    looks(world, LAST_PAUSE)
    assert [start.job for start in world.starts] == [job]


@pytest.mark.parametrize("grouped", ["before REOPEN", "after REOPEN"])
def test_reopen_is_about_the_problem_as_it_was_when_it_was_pressed(world, grouped):
    """The same bug comes as a finding of its own, from an open pull request, before REOPEN. Once it is in the problem, REOPEN takes
    the problem up again. While it is not, REOPEN says that the fix was wrong, so the bug is where it was."""
    store = FindingStore(RackDb(world.path), clock=world.clock)
    found = store.capture(report("sub-label-01"), agent(lineage_of(0xA), "rs-dev-a")).id
    resolved(world, found, 1)
    again = store.capture(report("sub-label-02"), reviewer(OTHER_PULL, "audit-000000000691")).id
    presses = [
        lambda: store.link(FindingLink(again, 1, "repeat", found)),
        lambda: store.transition(FindingDecision("reopen", found, 2, reason="Look at it again")),
    ]
    for press in presses if grouped == "before REOPEN" else reversed(presses):
        press()
    world.github = {OTHER_PULL: OPEN}
    job = pressed(world, found)
    looks(world)
    if grouped == "before REOPEN":
        assert held(world, job) == ("queued", "pull_open") and world.starts == []
    else:
        assert [start.job for start in world.starts] == [job]


def test_what_was_resolved_says_nothing_of_the_finding_it_is_grouped_under(world):
    """One was seen in an open pull request only. The other was fixed after that, where it had landed."""
    store = FindingStore(RackDb(world.path), clock=world.clock)
    found = store.capture(report("sub-label-01"), reviewer(OTHER_PULL, "audit-000000000691")).id
    fixed = store.capture(report("sub-label-02"), reviewer()).id
    world.clock.now += 60
    resolved(world, fixed, 1)
    store.link(FindingLink(fixed, 2, "repeat", found))
    world.github = {ITS_PULL: LANDED, OTHER_PULL: OPEN}
    job = pressed(world, found)
    looks(world)
    assert held(world, job) == ("queued", "pull_open") and world.looked == [[OTHER_PULL]]
    world.github[OTHER_PULL] = LANDED
    looks(world, LAST_PAUSE)
    assert [start.job for start in world.starts] == [job]


def test_a_problem_that_was_reopened_with_no_new_report_is_where_it_was_found(world):
    store = FindingStore(RackDb(world.path), clock=world.clock)
    found = store.capture(report("sub-label-01"), reviewer()).id
    world.clock.now += 60
    resolved(world, found, 1)
    store.transition(FindingDecision("reopen", found, 2, reason="The fix was wrong"))
    world.github = {ITS_PULL: OPEN}
    world.store.start("press-000009", [Asked(found, 3, BOX)], [BOX])
    looks(world)
    assert world.looked == [[ITS_PULL]] and world.starts == []
    world.github[ITS_PULL] = LANDED
    looks(world, LAST_PAUSE)
    assert len(world.starts) == 1


@pytest.mark.parametrize("now, said", [(OPEN, "pull_open"), (CLOSED, "pull_closed"), (ELSEWHERE, "pull_elsewhere")])
def test_a_job_that_is_started_now_waits_for_no_pull_request_also_in_a_later_bridge(world, now, said):
    world.github, world.profile = {ITS_PULL: now}, None
    _found, job = fix_of(world, reviewer())
    looks(world)
    looks(world, LAST_PAUSE)
    assert held(world, job) == ("queued", said)
    assert world.store.start_now(job)["held"] is None
    looked = len(world.looked)
    looks(world, LAST_PAUSE)
    assert held(world, job) == ("queued", "no_account")  # what else holds it still does
    world.bridge()
    world.profile = "claude-1"
    looks(world)
    assert [start.job for start in world.starts] == [job] and len(world.looked) == looked


def test_a_job_that_was_started_now_still_ends_with_its_problem(world):
    world.github, world.profile = {ITS_PULL: OPEN}, None
    found, job = fix_of(world, reviewer())
    world.store.start_now(job)
    FindingStore(RackDb(world.path)).decide_problem(FindingDecision("dismiss", found, 1, reason="It is on purpose"))
    world.profile = "claude-1"
    looks(world)
    assert held(world, job) == ("stopped", None) and world.starts == [] == world.looked


def test_a_new_bridge_asks_again_before_it_starts_anything(world):
    world.github = {ITS_PULL: OPEN}
    _found, job = fix_of(world, reviewer())
    looks(world)
    world.github[ITS_PULL] = LANDED
    world.bridge()
    world.advance()
    assert held(world, job) == ("queued", "pull_open")
    looks(world)
    assert len(world.starts) == 1


def test_github_is_asked_less_and_less_and_never_on_the_engines_own_pass(world):
    world.github = {ITS_PULL: OPEN}
    fix_of(world, reviewer())
    fix_of(world, reviewer(), press="press-000010")
    for _ in range(4 * 60):
        world.advance(15)
    assert world.looked == []
    for _ in range(24 * 60 * 4):
        world.clock.now += 15
        world.engine.pulls.advance()
    assert all(links == [ITS_PULL] for links in world.looked)  # two jobs, one question
    assert 90 < len(world.looked) < 130
    before = len(world.looked)
    looks(world, 30 * 24 * 3600)
    assert len(world.looked) == before + 1  # a pull request can be open for weeks


def test_switched_off_or_stopped_github_is_asked_nothing(world):
    world.github = {ITS_PULL: OPEN}
    fix_of(world, reviewer())
    world.advance()
    world.on = False
    world.engine.pulls.advance()
    world.on = True
    world.engine.stop()
    world.engine.pulls.advance()
    assert world.looked == []


def test_a_job_that_was_stopped_is_waited_for_no_more(world):
    world.github = {ITS_PULL: OPEN}
    _found, job = fix_of(world, reviewer())
    looks(world)
    world.store.stop(job)
    looks(world, LAST_PAUSE)
    assert len(world.looked) == 1 and world.engine.pulls._open is False and held(world, job) == ("stopped", None)


def test_the_two_threads_start_a_job_whose_pull_request_landed_and_one_look_that_fails_ends_nothing(world, monkeypatch):
    monkeypatch.setattr(session_engine, "TICK_SECONDS", 0.01)
    started, appears, became, failed = threading.Event(), world.appears, world.became, threading.Event()
    world.appears = lambda start: (appears(start), started.set())
    asked_on: set[str] = set()

    def breaks(links):
        asked_on.add(threading.current_thread().name)
        if not failed.is_set():
            failed.set()
            raise OSError("zebra")
        return became(links)

    world.became = breaks
    world.bridge()
    world.github = {ITS_PULL: LANDED}
    fix_of(world, reviewer())
    world.engine.start()
    try:
        assert started.wait(5)
    finally:
        world.engine.stop()
        for engine in (world.engine, world.engine.pulls):
            engine._thread.join(timeout=5)
            assert not engine._thread.is_alive()
    assert asked_on == {"fixes, their pull requests"}
    assert world.logged == ["fixes, their pull requests: a pass failed (OSError)"]


# ── STOP ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_stop_takes_a_queued_job_out_and_leaves_the_session_of_one_that_works(world):
    jobs = queued(world.store, world.path, 5)
    world.advance()
    world.advance()
    world.store.stop(jobs[3])
    world.store.stop(jobs[0])
    world.advance()
    assert world.states(jobs) == ["stopped", "working", "working", "stopped", "starting"]
    assert len(world.live) == 4 and world.closed == []


def test_a_stop_between_the_claim_and_the_start_gets_no_session(world):
    (job,) = queued(world.store, world.path)
    tell = world.engine.rack.tell

    def stopped_meanwhile(session: str, lineage: str) -> None:
        tell(session, lineage)
        world.store.stop(job)

    object.__setattr__(world.engine.rack, "tell", stopped_meanwhile)
    world.advance()
    assert world.states([job]) == ["stopped"] and world.starts == [] and world.lines == []


def test_a_stop_while_its_session_is_made_stays_a_stop(world):
    world.at_once = False
    (job,) = queued(world.store, world.path)
    world.advance()
    world.store.stop(job)
    world.appears(world.starts[0])
    world.advance()
    assert world.states([job]) == ["stopped"]
    assert refusal(world.store.of_session, world.starts[0].lineage["id"]).code == "job_over"


def test_no_job_is_started_by_an_engine_that_was_stopped(world):
    queued(world.store, world.path)
    world.engine.stop()
    world.advance()
    assert world.starts == []


def test_an_engine_that_is_stopped_in_a_pass_starts_no_more_of_it(world):
    jobs = queued(world.store, world.path, 3)
    world.before_start = world.engine.stop
    world.advance()
    assert [start.job for start in world.starts] == jobs[:1]


# ── The thread ───────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_thread_starts_what_a_press_queued_and_outlives_a_pass_that_failed(world, monkeypatch):
    monkeypatch.setattr(session_engine, "TICK_SECONDS", 0.01)
    started, appears = threading.Event(), world.appears
    world.appears = lambda start: (appears(start), started.set())
    store_queue, broken = world.store.queue, threading.Event()

    def breaks():
        if not broken.is_set():
            broken.set()
            raise OSError("zebra")
        return store_queue()

    object.__setattr__(world.store, "queue", breaks)
    world.engine.start()
    try:
        assert broken.wait(5)
        queued(store_at(world.path, prefix="7"), world.path)
        world.engine.wake()
        assert started.wait(5)
    finally:
        world.engine.stop()
        world.engine._thread.join(timeout=5)
    assert not world.engine._thread.is_alive() and world.logged == ["fixes: a pass failed (OSError)"]


# ── CLOSE SESSIONS, and what a session does ──────────────────────────────────────────────────────────────────────


def settled(world: World, how_many: int = 1) -> list[str]:
    jobs = queued(world.store, world.path, how_many)
    world.advance()
    world.advance()
    for job in jobs:
        world.store.stop(job)
    return jobs


def test_only_the_idle_sessions_of_settled_jobs_are_closed(world):
    idle, busy, asks = settled(world, 3)
    works, waits = queued(world.store, world.path, 5, "press-000002")[3:]
    world.store.set_limit(1)
    for job, state in ((idle, "free"), (busy, "background"), (asks, "attention")):
        world.turns(job, state)
    said = world.engine.close_sessions([idle, busy, asks, works, waits, "FIX-ffffffff"])
    assert said == {"closed": [idle], "left": [busy, asks]} and world.closed == [session_name(idle)]
    assert world.engine.close_sessions([idle]) == {"closed": [], "left": []}  # gone: in neither


def test_an_idle_session_of_a_job_that_works_is_left(world):
    (job,) = queued(world.store, world.path)
    world.advance()
    world.advance()
    world.turns(job, "free")
    assert world.engine.close_sessions([job]) == {"closed": [], "left": [job]}


def test_a_turn_that_began_right_before_the_close_keeps_its_session(world):
    (job,) = settled(world)
    world.turns(job, "free")
    world.before_close = lambda: world.turns(job, "busy")
    assert world.engine.close_sessions([job]) == {"closed": [], "left": [job]} and world.closed == []


def test_nothing_is_closed_while_tmux_cannot_be_read(world):
    (job,) = settled(world)
    world.readable = False
    assert world.engine.close_sessions([job]) == {"closed": [], "left": [job]}


@pytest.mark.parametrize(
    "state, now",
    [("free", "idle"), ("attention", "asks"), ("busy", "busy"), ("background", "busy"), ("unknown", "busy"), (None, "gone")],
)
def test_a_job_says_what_its_session_does_under_the_name_it_has_now(world, state, now):
    (job,) = queued(world.store, world.path)
    world.advance()
    starting = wire_job(world.job(job), {})
    assert starting["session"]["now"] is None  # not there yet is not gone
    world.advance()
    lineage = world.job(job)["lineage"]
    live = {lineage: LiveSession("renamed", state)} if state else {}
    said = wire_job(world.job(job), live)
    assert said["session"] == {"lineage": lineage, "name": "renamed" if state else session_name(job), "now": now}
    assert "lineage" not in said
    assert wire_job(world.job(job), None)["session"] == {"lineage": lineage, "name": session_name(job), "now": None}


# ── From the worktree plugin ─────────────────────────────────────────────────────────────────────────────────────

TIP = "a" * 40


class Plugin:
    """The worktree plugin's two in-process calls and its list."""

    def __init__(self, *answers: tuple[int, dict]) -> None:
        self.answers, self.created = list(answers), []

    def handle_get(self, subpath: str, _query: dict) -> tuple[int, dict]:
        assert subpath == "/repos"
        return 200, {"repos": [{"key": BOX, "path": "~/recipe-box", "base": "trunk"}]}

    def create_session(self, body: dict, lineage: dict) -> tuple[int, dict]:
        self.created.append((body, lineage))
        return self.answers.pop(0)

    def create_status(self, repo: str, branch: str) -> str | None:
        return "creating" if (repo, branch) == (BOX, "FIX-00000001") else None


def git_at(tip: str = TIP, code: int = 0):
    asked = []

    def git(argv: list[str]) -> tuple[int, str]:
        asked.append(argv)
        return (code, "") if "fetch" in argv else (0, tip)

    git.asked = asked
    return git


START = Start("FIX-00000001", BOX, "claude-1", {"id": "x", "purpose": "fix"})


def test_a_job_gets_a_branch_of_its_own_from_the_fetched_tip_of_the_base_branch():
    plugin, git = Plugin((202, {"created": True})), git_at()
    assert Worktrees(lambda: plugin, git).start(START) is None
    body = {"repo": BOX, "branch": "FIX-00000001", "profile": "claude-1", "permission_mode": "auto", "base": TIP}
    assert plugin.created == [(body, START.lineage)]
    root = str(Path("~/recipe-box").expanduser())
    assert git.asked[0][:3] == ["git", "-C", root] and git.asked[0][-1] == "+refs/heads/trunk:refs/remotes/origin/trunk"


def test_a_branch_that_an_earlier_start_left_is_used_again():
    plugin = Plugin((409, {"error": "taken"}), (202, {"created": True}))
    assert Worktrees(lambda: plugin, git_at()).start(START) is None
    again = plugin.created[1][0]
    assert again["existing"] is True and "base" not in again


@pytest.mark.parametrize(
    "answers",
    [[(400, {"error": "zebra"})], [(409, {}), (409, {})], [(200, {"created": False})], [(202, {"created": False})]],
    ids=["refused", "taken twice", "a session that was there", "a create that was under way"],
)
def test_a_start_that_made_no_session_of_its_own_failed(answers):
    assert Worktrees(lambda: Plugin(*answers), git_at()).start(START) == "failed"


def test_what_is_not_there_is_said_and_nothing_is_created():
    plugin = Plugin()
    assert Worktrees(lambda: None, git_at()).start(START) == "no_worktrees"
    assert Worktrees(lambda: object(), git_at()).repositories() is None  # a plugin from before these calls
    assert Worktrees(lambda: object(), git_at()).making("FIX-00000001", BOX) is None
    assert Worktrees(lambda: plugin, git_at()).start(START._replace(repository="other")) == "not_served"
    assert Worktrees(lambda: plugin, git_at(code=1)).start(START) == "failed"  # an old tip is no tip
    assert Worktrees(lambda: plugin, git_at("zebra")).start(START) == "failed"
    assert plugin.created == []


def test_the_session_has_the_name_that_the_plugin_gives_it():
    assert session_name("FIX-0a1b2c3d") == "wt-fix-0a1b2c3d"  # and plugins/worktree/tests/test_create_progress.py


def test_the_adapter_says_what_the_plugin_serves_and_makes():
    worktrees = Worktrees(lambda: Plugin(), git_at())
    assert worktrees.repositories() == [BOX]
    assert (worktrees.making("FIX-00000001", BOX), worktrees.making("FIX-00000002", BOX)) == ("creating", None)


def test_the_tip_is_the_one_that_origin_has_now(tmp_path):
    def git(argv: list[str]) -> tuple[int, str]:
        done = subprocess.run(argv, capture_output=True, text=True, check=False)
        return done.returncode, done.stdout.strip()

    def commit(where: Path) -> str:
        name = ["-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]
        assert git(["git", "-C", str(where), *name, "commit", "-q", "--allow-empty", "-m", "x"])[0] == 0
        return git(["git", "-C", str(where), "rev-parse", "HEAD"])[1]

    origin, clone = tmp_path / "origin", tmp_path / "clone"
    assert git(["git", "init", "-q", "-b", "main", str(origin)])[0] == 0
    commit(origin)
    assert git(["git", "clone", "-q", str(origin), str(clone)])[0] == 0
    newest = commit(origin)
    assert fetched_tip(git, str(clone), "main") == newest
    assert fetched_tip(git, str(clone), "gone") is None


# ── The bridge's half ────────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def fixing(bridge, tmp_path, monkeypatch):  # noqa: F811
    """The built handler of the playbooks' tests, with a worktree plugin whose create is a tmux session at once."""
    monkeypatch.setattr(fix_worktrees, "fetched_tip", lambda *_asked: TIP)
    monkeypatch.setattr(SubscriptionGate, "refusal", lambda _gate, _profile: None)
    monkeypatch.setattr(ProfileRegistry, "permission_refusal", lambda *_asked: None)
    made = Plugin()

    def create_session(body: dict, lineage: dict) -> tuple[int, dict]:
        made.created.append((body, lineage))
        bridge.tmux.panes[session_name(body["branch"])] = lineage
        return 202, {"created": True}

    made.create_session = create_session
    bridge.plugins = {**(getattr(bridge, "plugins", None) or {}), "worktree": made}
    bridge.made, bridge.path = made, tmp_path / "rack.sqlite"
    return bridge


def hook(handler, session: str, event: str) -> None:
    raw = json.dumps({"hook_event_name": event, "prompt": "go"}).encode()
    handler.path, handler.rfile = f"/hook?session={session}&event={event}", io.BytesIO(raw)
    handler.headers = {"Origin": "http://127.0.0.1:5173", "Content-Length": str(len(raw))}
    handler._handle_hook()


def fix_queue(fixing, how_many: int = 1) -> tuple[FixStore, list[str]]:
    store = fixing.fixes.store
    asked = [Asked(one, 1, BOX) for one in problems(fixing.path, how_many)]
    return store, [one.job["id"] for one in store.start("press-000001", asked, [BOX]).subjects]


def test_a_handler_that_was_only_built_starts_no_thread_and_with_the_switch_off_no_job(fixing):
    assert fixing.fixes._thread is None
    store, (job,) = fix_queue(fixing)
    fixing.fixes.advance()  # the switch is off until the operator turns it on
    assert store.jobs([job])[job]["state"] == "queued" and fixing.made.created == []


def test_the_bridge_starts_a_job_on_auto_and_queues_its_one_line_for_its_lineage(fixing):
    fixing.switches.save({"set": {SHARED_MEMORY: True}})
    store, (job,) = fix_queue(fixing)
    fixing.fixes.advance()
    fixing.fixes.advance()
    stored = store.jobs([job])[job]
    ((body, lineage),) = fixing.made.created
    assert stored["state"] == "working" and lineage == {"id": stored["lineage"], "purpose": "fix"}
    assert (body["branch"], body["profile"], body["permission_mode"]) == (job, "claude-a", "auto")
    with store.db.read() as conn:
        (line,) = conn.execute("SELECT session, lineage, kind, text, dropped FROM typed_queue").fetchall()
    assert tuple(line) == (session_name(job), stored["lineage"], FIRST_BRIEF_KIND, FIRST_LINE, None)
    assert "blank" not in json.dumps([body, tuple(line)])  # no word of the problem
    assert moves(fixing.path, job)[-1][0] == "up"


@pytest.mark.parametrize("gate", [(SubscriptionGate, "refusal"), (ProfileRegistry, "permission_refusal")], ids=["login", "mode"])
def test_an_account_that_can_start_no_worker_starts_no_job(fixing, monkeypatch, gate):
    fixing.switches.save({"set": {SHARED_MEMORY: True}})
    monkeypatch.setattr(*gate, lambda *_asked: "not this one")
    store, (job,) = fix_queue(fixing)
    fixing.fixes.advance()
    assert store.jobs([job])[job]["held"] == "no_account" and fixing.made.created == []


def test_the_bridge_closes_the_idle_session_of_a_settled_job(fixing):
    fixing.switches.save({"set": {SHARED_MEMORY: True}})
    store, (job,) = fix_queue(fixing)
    fixing.fixes.advance()
    store.stop(job)
    assert fixing.fixes.close_sessions([job]) == {"closed": [], "left": [job]}  # nothing is known of its state yet
    handler = object.__new__(fixing)
    handler._send_json = lambda *_answer: None
    hook(handler, session_name(job), "Stop")
    assert fixing.fixes.close_sessions([job]) == {"closed": [job], "left": []}
    assert session_name(job) not in fixing.tmux.panes


def test_the_end_of_a_turn_wakes_the_engine_and_a_turns_begin_does_not(fixing, monkeypatch):
    woken = []
    monkeypatch.setattr(fixing.fixes, "session_moved", lambda: woken.append(True))
    fixing.tmux.panes["wt-one"] = {"id": "0" * 8, "purpose": "fix"}
    handler = object.__new__(fixing)
    handler._send_json = lambda *_answer: None
    for event, said in (("UserPromptSubmit", []), ("Stop", [True])):
        hook(handler, "wt-one", event)
        assert woken == said
