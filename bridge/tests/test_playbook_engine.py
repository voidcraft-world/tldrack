"""The playbooks' engine (`tldrack/playbooks/engine.py`), on a rack with no tmux and no account: a run that goes to its end in
order, a bridge killed at every moment of a start, directories and accounts that are not free, what a step waits for, which
sessions CLOSE SESSIONS may close, and the bridge's own half (`main.py`): the session it starts, and that nothing starts with the switch off or from a built handler."""

from __future__ import annotations

import io
import json
import sqlite3
import subprocess
import threading
from itertools import count
from pathlib import Path

import pytest

from dev_page import DEV_SETTINGS
from tldrack import main as main_module
from tldrack import session_engine, snapshot
from tldrack.features import PLAYBOOKS, FeatureSwitches
from tldrack.icons import SessionIconStore
from tldrack.main import ShutdownControl, StatusStore, build_status_handler
from tldrack.models import SessionModelStore
from tldrack.playbooks.engine import (
    FIRST_PROMPT,
    FIRST_TURN_SECONDS,
    HELD_ACCOUNT,
    HELD_CLAUDE,
    HELD_DIRECTORY,
    HELD_LEFT_OVER,
    HELD_SAVED,
    HELD_SESSIONS,
    HELD_UNKNOWN,
    RETRY_SECONDS,
    LiveSession,
    PlaybookEngine,
    Start,
    held_by,
)
from tldrack.playbooks.engine import Rack as EngineRack
from tldrack.playbooks.store import PlaybookStore
from tldrack.playbooks.wire import PLAYBOOK_LINE_MAX, check_verb
from tldrack.profiles import PERMISSION_MODE_OPTION, PROMPT_KINDS, Profile, ProfileRegistry
from tldrack.rack_db import RackDb
from tldrack.session_engine import CLOSE_AFTER_SECONDS, START_GRACE_SECONDS
from tldrack.session_names import SessionNameStore

from test_playbook_store import agent, body_of, directories, press, save, saved, started, states, you
from test_profiles import CLAUDE_HELP
from test_shared_memory import Clock

T0 = 1_900_000_000


class Killed(BaseException):
    """The bridge process ends here: nothing after this line runs, no handler and no clean-up."""


class World:
    """What outlives a bridge: the clock, the disk, tmux and the accounts. `bridge()` is a new bridge on it."""

    def __init__(self, root: Path) -> None:
        self.root, self.clock = root, Clock(T0)
        self.live: dict[str, LiveSession] = {}
        self.starts: list[Start] = []
        self.kinds: tuple[str, ...] = PROMPT_KINDS
        self.unsaved: set[str] = set()
        self.closed: list[str] = []
        self.before_close = lambda: None
        self.close_fails = False
        self.names, self.asked, self.logged = count(1), [], []
        self.on = self.readable = self.closes = True
        self.holding: set[str] = set()
        self.held_asked = 0
        self.kill_at: str | None = None
        self.refuses: list[tuple[int, dict]] = []
        self.changed = 0
        self.store, self.engine = self.bridge()

    def bridge(self) -> tuple[PlaybookStore, PlaybookEngine]:
        self.store = PlaybookStore(RackDb(self.root / "rack.sqlite"), clock=self.clock)
        rack = EngineRack(
            sessions=self.sessions,
            resolve=self.resolve,
            pick=self.pick,
            spawn=self.spawn,
            close=self.close,
            on=lambda: self.on,
            closes=lambda: self.closes,
            holds=self.holds,
            changed=self.note_change,
            log=self.logged.append,
        )
        self.engine = PlaybookEngine(self.store, rack, monotonic=self.clock)
        return self.store, self.engine

    def holds(self, name: str) -> bool:
        self.held_asked += 1
        return name in self.holding

    def note_change(self) -> None:
        self.changed += 1

    def sessions(self):
        self.asked.append("tmux")
        return dict(self.live) if self.readable else None

    def resolve(self, directory) -> str:
        if directory in self.unsaved:
            raise ValueError("Launch directory is no longer saved; choose it again in Settings")
        return directory

    def pick(self, kinds) -> str | None:
        self.asked.append(kinds)
        return next((f"{kind}-1" for kind in self.kinds if kind in kinds), None)

    def spawn(self, start: Start) -> tuple[int, dict]:
        if self.kill_at == "before the spawn":
            raise Killed
        if self.refuses:
            return self.refuses.pop(0)
        self.starts.append(start)
        self.live[start.lineage["id"]] = LiveSession(f"vc-{next(self.names)}", "busy", prompted=True)
        if self.kill_at == "after the spawn":
            raise Killed
        return 201, {"ok": True}

    def close(self, name: str, still) -> tuple[int, dict]:
        """By name, as tmux closes one: whoever wears that name now."""
        self.before_close()
        if not still():
            return 409, {"error": "another one"}
        if self.close_fails:
            return 500, {"error": "tmux failed"}
        self.closed.append(name)
        self.live = {lineage: one for lineage, one in self.live.items() if one.name != name}
        return 200, {"ok": True, "killed": True}

    def directory(self, name: str) -> str:
        made = self.root / name
        made.mkdir(exist_ok=True)
        return str(made.resolve())

    # ── What agents and time do ──

    def lineage(self, run: str, step: str) -> str:
        return next(one["lineage"] for one in self.store.run(run)["steps"] if one["step"] == step)

    def turns(self, run: str, step: str, state: str, **more) -> None:
        """The session of a step is in this state now."""
        lineage = self.lineage(run, step)
        self.live[lineage] = self.live[lineage]._replace(state=state, **more)

    def says_done(self, run: str, step: str, *, turn_over: bool = True) -> None:
        self.store.verb(self.lineage(run, step), check_verb({"verb": "done", "text": f"{step} is tidy"}))
        if turn_over:
            self.turns(run, step, "free")

    def started_in(self) -> list[str]:
        return [Path(start.directory).name for start in self.starts]

    def needs(self, run_id: str, step_id: str):
        run = self.store.run(run_id)
        return self.engine.needs(run, next(step for step in run["steps"] if step["step"] == step_id), self.live)

    def pass_time(self, seconds: float) -> None:
        self.clock.now += seconds


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


# ── A run, from its first step to its end ─────────────────────────────────────────────────────────────────────────


def test_a_four_step_playbook_runs_to_its_end_in_order(world):
    """tides and moon together, then rocks after both, then shore after rocks. No turn's end starts anything by itself."""
    a, b, c, d = (world.directory(name) for name in ("tides", "moon", "rocks", "shore"))
    body = body_of(agent("t", a), agent("m", b), agent("r", c, "t", "m"), agent("s", d, "r"))
    run = started(world.store, body)
    world.engine.advance()
    assert world.started_in() == ["tides", "moon"] and set(states(world.store, run).values()) == {"running", "waiting"}
    world.says_done(run, "t")
    world.engine.advance()
    assert world.started_in() == ["tides", "moon"]
    world.says_done(run, "m")
    world.engine.advance()
    assert world.started_in() == ["tides", "moon", "rocks"]
    world.says_done(run, "r")
    world.engine.advance()
    world.says_done(run, "s")
    world.engine.advance()
    assert world.started_in() == ["tides", "moon", "rocks", "shore"]
    assert world.store.run(run)["state"] == "done" and set(states(world.store, run).values()) == {"done"}
    assert {start.prompt for start in world.starts} == {FIRST_PROMPT}
    assert [start.title for start in world.starts] == ["Step t", "Step m", "Step r", "Step s"]
    assert all(start.lineage["purpose"] == "playbook" for start in world.starts)
    assert len({start.lineage["id"] for start in world.starts}) == 4


def test_the_step_holds_the_lineage_of_its_session(world):
    run = started(world.store, body_of(agent("t", world.directory("tides"))))
    world.engine.advance()
    assert world.lineage(run, "t") == world.starts[0].lineage["id"]


def test_a_turn_that_ends_without_done_starts_nothing_after_it(world):
    run = started(world.store, body_of(agent("t", world.directory("tides")), agent("m", world.directory("moon"), "t")))
    world.engine.advance()
    world.turns(run, "t", "free")
    for _ in range(3):
        world.pass_time(600)
        world.engine.advance()
    assert world.started_in() == ["tides"] and states(world.store, run) == {"t": "running", "m": "waiting"}
    assert world.needs(run, "t") == ("stopped", None)


def test_nothing_is_asked_without_an_open_run_or_with_the_switch_off(world):
    world.engine.advance()
    assert world.asked == [] and world.changed == 0
    run = started(world.store, body_of(agent("t", world.directory("tides"))))
    world.on = False
    world.engine.advance()
    assert world.asked == [] and world.starts == [] and states(world.store, run) == {"t": "ready"}
    world.on = True
    world.engine.advance()
    assert world.started_in() == ["tides"]


def test_a_you_step_starts_no_session(world):
    run = started(world.store, body_of(you("y"), agent("t", world.directory("tides"), "y")))
    world.engine.advance()
    assert world.starts == [] and world.needs(run, "y") == ("you", None)
    world.store.settle(press("done", run, "y", 1))
    world.engine.advance()
    assert world.started_in() == ["tides"]


def test_a_stopped_run_starts_nothing_more(world):
    run = started(world.store, body_of(agent("t", world.directory("tides")), agent("m", world.directory("moon"), "t")))
    world.engine.advance()
    world.store.stop({"action": "stop", "run": run, "if_rev": 1})
    world.turns(run, "t", "free")
    world.engine.advance()
    assert world.started_in() == ["tides"] and world.needs(run, "t") == (None, None)


def test_a_stop_between_the_claim_and_the_spawn_starts_no_session(world, monkeypatch):
    run = started(world.store, body_of(agent("t", world.directory("tides"))))
    claim = PlaybookStore.claim_ready

    def claim_then_stop(self, *args, **more):
        claimed = claim(self, *args, **more)
        self.stop({"action": "stop", "run": run, "if_rev": 1})
        return claimed

    monkeypatch.setattr(PlaybookStore, "claim_ready", claim_then_stop)
    world.engine.advance()
    assert world.starts == [] and world.store.run(run)["state"] == "stopped"


# ── A start is made once ──────────────────────────────────────────────────────────────────────────────────────────


def test_a_bridge_killed_between_the_claim_and_the_spawn_starts_the_step_once(world):
    run = started(world.store, body_of(agent("t", world.directory("tides"))))
    world.kill_at = "before the spawn"
    with pytest.raises(Killed):
        world.engine.advance()
    assert states(world.store, run) == {"t": "starting"} and world.starts == []
    world.kill_at = None
    world.bridge()
    world.engine.advance()  # tmux may still be making the session the dead bridge asked for
    assert states(world.store, run) == {"t": "starting"} and world.starts == []
    world.pass_time(START_GRACE_SECONDS)
    world.engine.advance()
    world.engine.advance()
    assert world.started_in() == ["tides"] and states(world.store, run) == {"t": "running"}


def test_a_bridge_killed_between_the_spawn_and_the_write_starts_the_step_once(world):
    run = started(world.store, body_of(agent("t", world.directory("tides"))))
    world.kill_at = "after the spawn"
    with pytest.raises(Killed):
        world.engine.advance()
    assert states(world.store, run) == {"t": "starting"}
    world.kill_at = None
    world.bridge()
    world.engine.advance()
    world.pass_time(START_GRACE_SECONDS * 3)
    world.engine.advance()
    assert world.started_in() == ["tides"] and states(world.store, run) == {"t": "running"}


def test_a_session_that_comes_late_is_the_one_and_no_other_is_started(world):
    run = started(world.store, body_of(agent("t", world.directory("tides"))))
    world.refuses = [(500, {"error": "tmux new-session timed out"})]
    world.engine.advance()
    world.engine.advance()
    assert states(world.store, run) == {"t": "starting"}
    world.live[world.lineage(run, "t")] = LiveSession("vc-9", "unknown")
    world.pass_time(START_GRACE_SECONDS)
    world.engine.advance()
    assert world.starts == [] and states(world.store, run) == {"t": "running"}


def test_tmux_that_cannot_be_read_decides_nothing(world):
    run = started(world.store, body_of(agent("t", world.directory("tides")), agent("m", world.directory("moon"))))
    world.kill_at = "before the spawn"
    with pytest.raises(Killed):
        world.engine.advance()
    world.kill_at, world.readable = None, False
    world.bridge()
    for _ in range(3):
        world.pass_time(START_GRACE_SECONDS)
        world.engine.advance()
    assert states(world.store, run) == {"t": "starting", "m": "ready"} and world.starts == []


def test_two_passes_at_once_start_a_step_once(world):
    started(world.store, body_of(agent("t", world.directory("tides")), agent("m", world.directory("moon"))))
    _, other = world.bridge()
    engines = [world.engine, other, world.engine, other]
    threads = [threading.Thread(target=engine.advance) for engine in engines]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(world.started_in()) == ["moon", "tides"]


def test_a_refused_start_gives_the_step_back_and_waits_before_the_next_one(world):
    run = started(world.store, body_of(agent("t", world.directory("tides"))))
    world.refuses = [(400, {"error": "the hooks\nare \x1b[31mmissing\u2028" + "x" * 900})]
    world.engine.advance()
    needs, line = world.needs(run, "t")
    assert (
        needs == "held" and line.startswith("No session started: the hooks are [31mmissing x") and len(line) <= PLAYBOOK_LINE_MAX
    )
    rev = world.store.run(run)["steps"][0]["rev"]
    world.pass_time(RETRY_SECONDS - 1)
    world.engine.advance()
    assert world.starts == [] and world.store.run(run)["steps"][0]["rev"] == rev and world.needs(run, "t") == ("held", line)
    world.pass_time(1)
    world.engine.advance()
    assert world.started_in() == ["tides"] and world.needs(run, "t") == (None, None)


def test_a_spawn_that_raises_is_logged_by_its_type_alone_and_is_not_made_twice(world):
    run = started(world.store, body_of(agent("t", world.directory("tides"))))

    def broken(_start):
        raise RuntimeError("a secret path")

    object.__setattr__(world.engine.rack, "spawn", broken)
    world.engine.advance()
    assert states(world.store, run) == {"t": "starting"}
    assert world.logged == ["playbooks: a session could not be started (RuntimeError)"]


# ── What a step waits for before it can start ─────────────────────────────────────────────────────────────────────


def test_parallel_runs_can_share_a_directory_but_other_playbooks_and_same_run_steps_wait(world):
    directory = world.directory("tides")
    body = {**body_of(agent("one", directory), agent("two", directory)), "parallel": True}
    book = saved(world.store, body)
    action = {"action": "run", "id": book, "if_rev": 1}
    first, second = [world.store.start_run({**action, "request_id": key}, [directory]).run["id"] for key in ("first", "second")]
    third = started(world.store, body)
    world.engine.advance()
    assert len(world.starts) == 2
    assert world.lineage(first, "one") != world.lineage(second, "one")
    for run in (first, second):
        assert states(world.store, run) == {"one": "running", "two": "ready"}
    assert world.needs(third, "one") == ("held", HELD_DIRECTORY)
    assert world.store.claim_ready(third) is None
    world.store.stop({"action": "stop", "run": first, "if_rev": 1})
    world.says_done(second, "one")
    world.engine.advance()
    assert len(world.starts) == 2
    world.turns(first, "one", "free")
    world.engine.advance()
    assert states(world.store, second)["two"] == "running"
    assert states(world.store, third)["one"] == "ready"


def test_two_steps_of_one_directory_run_one_after_the_other(world):
    tides = world.directory("tides")
    run = started(world.store, body_of(agent("one", tides), agent("two", tides)))
    world.engine.advance()
    assert len(world.starts) == 1 and world.needs(run, "two") == ("held", HELD_DIRECTORY)
    world.says_done(run, "one", turn_over=False)
    world.engine.advance()
    assert len(world.starts) == 1 and world.needs(run, "two") == ("held", held_by(HELD_LEFT_OVER, "vc-1"))
    world.turns(run, "one", "free")
    world.engine.advance()
    assert len(world.starts) == 2 and states(world.store, run) == {"one": "done", "two": "running"}


@pytest.mark.parametrize("state", ["busy", "attention", "background", "unknown"])
def test_a_step_skipped_in_the_middle_of_its_turn_keeps_its_directory(world, state):
    tides = world.directory("tides")
    run = started(world.store, body_of(agent("one", tides), agent("two", tides, "one")))
    world.engine.advance()
    world.turns(run, "one", state)
    world.store.settle(press("skip", run, "one", world.store.run(run)["steps"][0]["rev"]))
    world.engine.advance()
    why = held_by(HELD_UNKNOWN if state == "unknown" else HELD_LEFT_OVER, "vc-1")
    assert len(world.starts) == 1 and world.needs(run, "two") == ("held", why)
    world.live.clear()  # the operator closed it
    world.engine.advance()
    assert len(world.starts) == 2


def test_a_session_about_to_begin_its_first_turn_keeps_its_directory(world):
    tides = world.directory("tides")
    run = started(world.store, body_of(agent("one", tides), agent("two", tides, "one")))
    world.engine.advance()
    world.turns(run, "one", "free", prompted=False)
    world.store.settle(press("skip", run, "one", world.store.run(run)["steps"][0]["rev"]))
    world.engine.advance()
    assert len(world.starts) == 1
    world.pass_time(FIRST_TURN_SECONDS)
    world.engine.advance()
    assert len(world.starts) == 2


def test_the_sessions_of_a_stopped_run_hold_back_another_run(world):
    tides = world.directory("tides")
    stopped = started(world.store, body_of(agent("t", tides)))
    world.engine.advance()
    world.store.stop({"action": "stop", "run": stopped, "if_rev": 1})
    run = started(world.store, body_of(agent("t", tides), title="Again"))
    world.engine.advance()
    assert len(world.starts) == 1 and world.needs(run, "t") == ("held", held_by(HELD_LEFT_OVER, "vc-1"))
    world.turns(stopped, "t", "free")
    world.engine.advance()
    assert len(world.starts) == 2


def test_a_held_step_names_the_session_that_holds_it_whatever_it_is_called(world):
    tides = world.directory("tides")
    stopped = started(world.store, body_of(agent("t", tides)))
    world.engine.advance()
    world.store.stop({"action": "stop", "run": stopped, "if_rev": 1})
    run = started(world.store, body_of(agent("t", tides), title="Again"))
    for name, shown in (
        ("tide-watch", "tide-watch"),
        ("{0}\n{x}\x1b[31m", "{0} {x}"),
        ("x" * 900, "x" * 100),
        ("\x1b", "A session"),
    ):
        world.turns(stopped, "t", "unknown", name=name)
        world.engine.advance()
        needs, line = world.needs(run, "t")
        assert needs == "held" and line.startswith(shown) and "rack cannot tell" in line and len(line) <= PLAYBOOK_LINE_MAX
        assert check_verb({"verb": "ask", "text": line})  # one line of the wire's


def test_a_step_settled_while_the_account_is_picked_still_keeps_its_directory(world):
    """The store lets go of a directory between the engine's look and its claim, while the agent is still in its turn."""
    tides = world.directory("tides")
    run = started(world.store, body_of(agent("one", tides), agent("two", tides)))
    world.engine.advance()
    view = world.engine._look()
    world.says_done(run, "one", turn_over=False)
    assert world.store.claim_ready(run, view.blocked(view.runs[run])) is None
    assert world.store.claim_ready(run) is not None  # the store alone would start it


def test_three_sessions_of_a_run_at_once(world):
    names = ("tides", "moon", "rocks", "shore")
    run = started(world.store, body_of(*(agent(name, world.directory(name)) for name in names)))
    world.engine.advance()
    assert world.started_in() == ["tides", "moon", "rocks"] and world.needs(run, "shore") == ("held", HELD_SESSIONS)
    world.says_done(run, "moon")
    world.engine.advance()
    assert world.started_in()[3:] == ["shore"]


def test_a_step_with_skills_takes_a_claude_account_and_holds_nobody_else(world):
    """Both steps are in one directory, and the one that cannot start comes first."""
    tides = world.directory("tides")
    run = started(world.store, body_of(agent("skilled", tides, skills=["tidy"]), agent("plain", tides)))
    world.kinds = ("codex",)
    world.engine.advance()
    assert [start.profile for start in world.starts] == ["codex-1"]
    assert states(world.store, run) == {"skilled": "ready", "plain": "running"}
    world.says_done(run, "plain")
    world.engine.advance()
    assert world.needs(run, "skilled") == ("held", HELD_CLAUDE)
    world.kinds = ("codex", "claude")
    world.engine.advance()
    assert [start.profile for start in world.starts] == ["codex-1", "claude-1"]


def test_no_account_leaves_each_step_ready_unclaimed_and_is_asked_once_a_pass(world):
    run = started(world.store, body_of(*(agent(name, world.directory(name)) for name in ("tides", "moon"))))
    world.kinds = ()
    for _ in range(3):
        world.engine.advance()
    assert [step["rev"] for step in world.store.run(run)["steps"]] == [1, 1]
    assert world.needs(run, "moon") == ("held", HELD_ACCOUNT) and world.asked.count(PROMPT_KINDS) == 3
    assert world.changed == 1  # the page is told once, not at every look


def test_a_directory_that_is_no_longer_saved_gets_no_session(world):
    tides = world.directory("tides")
    run = started(world.store, body_of(agent("t", tides)))
    world.unsaved = {tides}
    world.engine.advance()
    assert world.starts == [] and world.needs(run, "t") == ("held", HELD_SAVED)
    assert world.store.run(run)["steps"][0]["rev"] == 1
    world.unsaved = set()
    world.engine.advance()
    assert world.started_in() == ["tides"]


def test_a_link_that_points_elsewhere_since_run_gets_no_session(world):
    tides, link = world.directory("tides"), world.root / "link"
    link.symlink_to(tides)
    run = started(world.store, body_of(agent("t", str(link))))
    link.unlink()
    link.symlink_to(world.directory("private"))
    world.unsaved = {world.directory("private")}
    world.engine.advance()
    assert world.starts == [] and world.needs(run, "t") == ("held", HELD_SAVED)


def test_a_directory_unsaved_between_the_look_and_the_start_gives_the_step_back(world):
    tides = world.directory("tides")
    run = started(world.store, body_of(agent("t", tides)))
    pick = world.pick

    def unsaved_meanwhile(kinds):
        world.unsaved = {tides}
        return pick(kinds)

    object.__setattr__(world.engine.rack, "pick", unsaved_meanwhile)
    world.engine.advance()
    assert world.starts == [] and states(world.store, run) == {"t": "ready"} and world.needs(run, "t") == ("held", HELD_SAVED)


# ── `needs` of a step at work ─────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("session", "needs"),
    [
        (LiveSession("vc-1", "busy"), None),
        (LiveSession("vc-1", "background"), None),
        (LiveSession("vc-1", "unknown"), None),
        (LiveSession("vc-1", "attention"), "asks"),
        (LiveSession("vc-1", "free", prompted=True), "stopped"),
        (LiveSession("vc-1", "free"), None),
        (LiveSession("vc-1", "busy", ended=True), "stopped"),
        (None, "gone"),
    ],
)
def test_needs_of_a_running_step_is_read_off_its_session_and_moves_nothing(world, session, needs):
    run = started(world.store, body_of(agent("t", world.directory("tides"))))
    world.engine.advance()
    lineage = world.lineage(run, "t")
    world.live = {lineage: session} if session is not None else {}
    before = world.store.run(run)
    world.engine.advance()
    assert world.needs(run, "t") == (needs, None) and world.store.run(run) == before


def test_a_prompt_that_was_lost_reads_stopped(world):
    run = started(world.store, body_of(agent("t", world.directory("tides"))))
    world.engine.advance()
    world.turns(run, "t", "free", prompted=False)
    world.pass_time(FIRST_TURN_SECONDS)
    assert world.needs(run, "t") == ("stopped", None)


# ── CLOSE SESSIONS ────────────────────────────────────────────────────────────────────────────────────────────────


def over(world: World, *names: str) -> str:
    """A run that was stopped with a session at work for each of these steps."""
    run = started(world.store, body_of(*(agent(name, world.directory(name)) for name in names)))
    world.engine.advance()
    world.store.stop({"action": "stop", "run": run, "if_rev": 1})
    return run


def close(world: World, run: str):
    return world.engine.close_sessions({"action": "close_sessions", "run": run, "if_rev": 2})


@pytest.mark.parametrize(
    ("session", "closes"),
    [
        ({"state": "free"}, True),
        ({"state": "busy", "ended": True}, True),  # its job is over, and its pane is held open
        ({"state": "busy"}, False),
        ({"state": "background"}, False),
        ({"state": "attention"}, False),
        ({"state": "unknown"}, False),
        ({"state": "free", "prompted": False}, False),  # about to begin its first turn
    ],
)
def test_only_a_session_that_is_known_to_be_idle_is_closed(world, session, closes):
    run = over(world, "tides")
    world.turns(run, "tides", **session)
    assert close(world, run) == ((["tides"], []) if closes else ([], ["tides"]))
    assert world.closed == (["vc-1"] if closes else []) and len(world.live) == (0 if closes else 1)


def test_a_session_that_is_gone_is_in_neither_list_and_a_name_that_is_used_again_is_left(world):
    run = over(world, "tides", "moon")
    world.turns(run, "tides", "free")
    del world.live[world.lineage(run, "moon")]
    world.live["another"] = LiveSession("vc-2", "free", prompted=True)
    assert close(world, run) == (["tides"], []) and world.closed == ["vc-1"]
    assert close(world, run) == ([], []) and list(world.live) == ["another"]


def test_a_renamed_session_is_closed_by_the_name_it_has_now(world):
    run = over(world, "tides")
    world.turns(run, "tides", "free", name="tide-watch")
    assert close(world, run) == (["tides"], []) and world.closed == ["tide-watch"]


@pytest.mark.parametrize("meanwhile", ["a turn began", "another took its name", "tmux went quiet"])
def test_what_happens_between_the_look_and_the_close_is_seen(world, meanwhile):
    run = over(world, "tides")
    world.turns(run, "tides", "free")

    def happens() -> None:
        if meanwhile == "a turn began":
            world.turns(run, "tides", "busy")
        elif meanwhile == "another took its name":
            world.turns(run, "tides", "free", name="tide-watch")
            world.live["another"] = LiveSession("vc-1", "free", prompted=True)
        else:
            world.readable = False

    world.before_close = happens
    assert close(world, run) == ([], ["tides"]) and world.closed == []


def test_a_close_that_fails_leaves_the_session_and_goes_on(world):
    run = over(world, "tides", "moon")
    for name in ("tides", "moon"):
        world.turns(run, name, "free")
    world.close_fails = True
    assert close(world, run) == ([], ["tides", "moon"]) and len(world.live) == 2


def test_with_no_tmux_to_read_nothing_is_closed(world):
    run = over(world, "tides")
    world.turns(run, "tides", "free")
    world.readable = False
    assert close(world, run) is None and world.closed == []


def test_a_run_never_closes_the_sessions_of_another(world):
    first = over(world, "tides")
    second = over(world, "moon")
    for run, name in ((first, "tides"), (second, "moon")):
        world.turns(run, name, "free")
    assert close(world, second) == (["moon"], []) and world.closed == ["vc-2"]


# ── A step that is done gives its session back ─────────────────────────────────────────────────────────────────────


def finished(world: World, name: str) -> str:
    """A run whose one step is done, with its session idle."""
    run = started(world.store, body_of(agent(name, world.directory(name))))
    world.engine.advance()
    world.says_done(run, name)
    return run


def after_a_minute(world) -> list[str]:
    """What was closed once the engine has looked, and again when the time is over."""
    world.engine.advance()
    world.pass_time(CLOSE_AFTER_SECONDS)
    world.engine.advance()
    return world.closed


def test_the_session_of_a_done_step_is_closed_a_minute_after_it_went_idle_and_the_others_go_on(world):
    run = started(world.store, body_of(agent("t", world.directory("tides")), agent("m", world.directory("moon"), "t")))
    world.engine.advance()
    world.says_done(run, "t", turn_over=False)
    world.engine.advance()
    world.pass_time(CLOSE_AFTER_SECONDS * 5)
    world.engine.advance()
    assert world.closed == [], "its turn is not over"
    world.turns(run, "t", "free")
    world.engine.advance()
    world.pass_time(CLOSE_AFTER_SECONDS - 1)
    world.engine.advance()
    assert world.closed == []
    world.pass_time(1)
    world.engine.advance()
    assert world.closed == ["vc-1"] and world.started_in() == ["tides", "moon"]
    step = next(step for step in world.store.run(run)["steps"] if step["step"] == "t")
    assert (step["state"], step["result"]) == ("done", "t is tidy")


def test_the_last_step_of_a_run_is_closed_after_the_run_is_over_and_then_tmux_is_left_alone(world):
    run = started(world.store, body_of(agent("t", world.directory("tides"))))
    world.engine.advance()
    world.says_done(run, "t")
    world.engine.advance()
    assert world.store.run(run)["state"] == "done" and world.engine._open, "there is a session left to look at"
    assert after_a_minute(world) == ["vc-1"] and not world.engine._open
    world.asked.clear()
    world.engine.advance()
    assert world.asked == []


@pytest.mark.parametrize(
    "session",
    [{"kept": True}, {"state": "attention"}, {"state": "background"}, {"state": "unknown"}, {"state": "busy"}],
)
def test_a_session_that_is_wanted_or_at_work_stays_and_goes_a_minute_after_that_is_over(world, session):
    run = finished(world, "tides")
    world.turns(run, "tides", **{"state": "free", **session})
    assert after_a_minute(world) == [] and world.engine._open
    world.turns(run, "tides", "free", kept=False)
    world.engine.advance()
    assert world.closed == [], "the minute starts again"
    assert after_a_minute(world) == ["vc-1"]


def test_an_open_pull_request_or_an_unsent_line_keeps_its_session_until_it_is_gone(world):
    finished(world, "tides")
    world.holding = {"vc-1"}
    assert after_a_minute(world) == [] and world.engine._open
    world.holding = set()
    assert after_a_minute(world) == ["vc-1"]


def test_a_session_that_was_written_to_again_or_reopened_is_the_operators(world):
    run = finished(world, "tides")
    world.turns(run, "tides", "free", began=world.clock.now + 5.0)
    assert after_a_minute(world) == [] and not world.engine._open
    world.turns(run, "tides", "free", began=0.0)
    assert after_a_minute(world) == [], "decided once"


def test_a_step_without_done_keeps_its_session_and_so_does_a_skipped_one(world):
    run = started(world.store, body_of(agent("t", world.directory("tides")), agent("m", world.directory("moon"))))
    world.engine.advance()
    for name in ("t", "m"):
        world.turns(run, name, "free")
    rev = next(step["rev"] for step in world.store.run(run)["steps"] if step["step"] == "m")
    world.store.settle(press("skip", run, "m", rev))
    assert after_a_minute(world) == []


def test_switched_off_nothing_is_closed_and_no_step_from_before_this_bridge_is(world):
    finished(world, "tides")
    world.closes = False
    assert after_a_minute(world) == [] and not world.engine._open
    world.closes = True
    world.pass_time(60)
    world.bridge()  # nobody can say what was typed to it before this one
    assert after_a_minute(world) == []


@pytest.mark.parametrize("meanwhile", ["a turn began", "it was opened", "another took its name", "tmux went quiet"])
def test_a_done_session_is_looked_at_again_right_before_it_is_closed(world, meanwhile):
    run = finished(world, "tides")

    def happens() -> None:
        if meanwhile == "a turn began":
            world.turns(run, "tides", "busy")
        elif meanwhile == "it was opened":
            world.turns(run, "tides", "free", kept=True)
        elif meanwhile == "another took its name":
            world.turns(run, "tides", "free", name="tide-watch")
            world.live["another"] = LiveSession("vc-1", "free", prompted=True)
        else:
            world.readable = False

    world.before_close = happens
    assert after_a_minute(world) == [] and world.engine._open


# ── Its thread ────────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_thread_looks_at_start_when_woken_and_on_a_tick_only_while_a_run_is_open(world, monkeypatch):
    monkeypatch.setattr(session_engine, "TICK_SECONDS", 0.01)
    looks, looked = [], threading.Semaphore(0)
    advance = world.engine.advance

    def counted():
        advance()
        looks.append(world.engine._open)
        looked.release()

    world.engine.advance = counted
    world.engine.start()
    try:
        assert looked.acquire(timeout=5)
        world.engine.session_moved()  # no run is open: nothing to look at
        assert not looked.acquire(timeout=0.2) and looks == [False]
        started(world.store, body_of(agent("t", world.directory("tides"))))
        world.engine.wake()
        assert all(looked.acquire(timeout=5) for _ in range(3)) and looks[1:4] == [True] * 3
        assert world.started_in() == ["tides"]
    finally:
        world.engine.stop()
        world.engine._thread.join(timeout=5)
    assert not world.engine._thread.is_alive()


def test_a_stopped_engine_starts_nothing(world):
    started(world.store, body_of(agent("t", world.directory("tides"))))
    world.engine.stop()
    world.engine.advance()
    assert world.starts == []


# ── The bridge's half ─────────────────────────────────────────────────────────────────────────────────────────────


class Tmux:
    """The calls the bridge makes of tmux: `new-session` puts a stamped session in what `list-panes` answers."""

    def __init__(self) -> None:
        self.spawned: list[list[str]] = []
        self.panes: dict[str, dict] = {}

    def run(self, argv, **_kwargs):
        argv = list(argv)
        if "new-session" in argv:
            self.spawned.append(argv)
            self.panes[argv[argv.index("-s") + 1]] = json.loads(argv[-1])
        elif "@vc_lineage" in argv:
            self.panes[argv[argv.index("-t") + 1].strip("=:")] = json.loads(argv[-1])
        if "kill-session" in argv and self.panes.pop(argv[-1].removeprefix("="), None) is None:
            return subprocess.CompletedProcess(argv, 1, "", f"can't find session: {argv[-1]}")
        return subprocess.CompletedProcess(argv, 0, "", "")

    def sessions(self) -> dict[str, dict]:
        bare = {"title": None, "attached": False, "cwd": None}
        return {name: {**bare, "lineage": lineage} for name, lineage in self.panes.items()}


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    """A built handler with everything a playbook run needs, behind a stand-in tmux."""
    tmux = Tmux()
    monkeypatch.setattr(subprocess, "run", tmux.run)
    monkeypatch.setattr(main_module, "list_tmux_sessions", tmux.sessions)
    monkeypatch.setattr(main_module, "read_tmux_sessions", tmux.sessions)
    monkeypatch.setattr(main_module, "list_tmux_clients", dict)
    (tmp_path / ".claude-a").mkdir()
    registry = ProfileRegistry(
        [Profile("claude-a", "A", "claude", str(tmp_path / ".claude-a"), True)],
        "claude-a",
        home=tmp_path,
        source="file",
        which=lambda name: f"/usr/bin/{name}",
    )
    monkeypatch.setattr(registry, "_help_of", lambda _cli: CLAUDE_HELP)
    switches = FeatureSwitches()
    cls = build_status_handler(
        store=StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1234, "status_port": 7682, "started_at": 0},
        control=ShutdownControl("status-only"),
        start_dir=str(tmp_path),
        profiles=registry,
        auto_names=(names := SessionNameStore(tmp_path / "names.json")),
        rack_db=RackDb(tmp_path / "rack.sqlite"),
        settings=DEV_SETTINGS,
        features=switches,
        topic_ask=lambda *_asked: pytest.fail("the bridge calls no model for a playbook run"),
    )
    cls.names = names
    cls.tmux, cls.switches, cls.root = tmux, switches, str(tmp_path.resolve())
    return cls


def test_the_bridge_starts_a_step_on_auto_in_its_directory_with_the_fixed_prompt(bridge):
    bridge.switches.save({"set": {PLAYBOOKS: True}})
    store = bridge.playbooks.store
    run = started(store, body_of(agent("t", bridge.root, title="Tidy the tide tables", instruction="Say nothing of this.")))
    bridge.playbooks.advance()
    (argv,) = bridge.tmux.spawned
    assert argv[:7] == ["tmux", "new-session", "-d", "-s", "vc-1", "-c", bridge.root]
    line = " ".join(argv)
    assert "tldrack playbook brief" in line and "Say nothing of this." not in line
    assert "--permission-mode auto" in line and argv[argv.index(PERMISSION_MODE_OPTION) + 1] == "auto"
    step = store.run(run)["steps"][0]
    assert json.loads(argv[-1]) == {"id": step["lineage"], "purpose": "playbook"} and step["state"] == "running"
    (row,) = [row for row in object.__new__(bridge).snapshot_payload()["sessions"] if row["session"] == "vc-1"]
    assert row["lineage"]["purpose"] == "playbook" and "tide" in row["auto_name"]
    assert row["playbook"]["step_title"] == "Tidy the tide tables"
    bridge.playbooks.advance()
    assert len(bridge.tmux.spawned) == 1


def rows_of(bridge) -> dict[str, dict]:
    return {row["session"]: row for row in object.__new__(bridge).snapshot_payload()["sessions"]}


def test_a_row_says_which_step_it_holds_in_ids_and_titles_alone(bridge, monkeypatch):
    bridge.switches.save({"set": {PLAYBOOKS: True}})
    store = bridge.playbooks.store
    body = body_of(agent("t", bridge.root, title="Tidy the tide tables", instruction="zebra"), title="Low tide")
    playbook = saved(store, body)
    run = store.start_run({"action": "run", "id": playbook, "if_rev": 1, "note": "zebra"}, directories(body)).run["id"]
    bridge.playbooks.advance()
    lineage = store.run(run)["steps"][0]["lineage"]
    store.verb(lineage, {"verb": "sub", "text": "zebra"})
    bridge.tmux.panes["by-hand"] = {"id": "0" * 8 + lineage[8:], "purpose": "playbook"}  # holds no step
    bridge.tmux.panes["planner"] = {"id": "1" * 8 + lineage[8:], "purpose": "plan"}
    said = {"run": run, "playbook": playbook, "step": "t", "title": "Low tide", "step_title": "Tidy the tide tables"}
    assert {name: row.get("playbook") for name, row in rows_of(bridge).items()} == {
        "vc-1": said,
        "by-hand": None,
        "planner": None,
    }
    assert "playbook" not in rows_of(bridge)["by-hand"] and "zebra" not in json.dumps(rows_of(bridge))

    # The titles are the run's own: a later version of the playbook does not rename what is at work.
    save(store, playbook, 1, body_of(agent("t", bridge.root, title="Other"), title="Other"))
    assert rows_of(bridge)["vc-1"]["playbook"] == said
    store.stop({"action": "stop", "run": run, "if_rev": 1})
    assert rows_of(bridge)["vc-1"]["playbook"] == said  # the way back to its board, also once the run is over

    # Renamed by hand: the row still knows its step, and carries no label that could stand in for the new name.
    bridge.tmux.panes["tides"] = bridge.tmux.panes.pop("vc-1")
    bridge.names.manual("vc-1", "tides")
    renamed = rows_of(bridge)["tides"]
    assert renamed["playbook"] == said and "auto_name" not in renamed

    def fails(*_asked):
        raise sqlite3.OperationalError("zebra")

    logged = []
    with monkeypatch.context() as patched:
        patched.setattr(type(store), "session_rows", fails)
        object.__setattr__(bridge.playbooks.rack, "log", logged.append)
        assert "playbook" not in rows_of(bridge)["tides"]
    assert logged and "zebra" not in "".join(logged)

    bridge.switches.save({"set": {PLAYBOOKS: False}})
    monkeypatch.setattr(type(store), "session_rows", lambda *_asked: pytest.fail("off, the store is not read"))
    assert not [name for name, row in rows_of(bridge).items() if "playbook" in row]


def test_a_step_waits_for_an_account_that_supports_auto_mode(bridge, monkeypatch):
    bridge.switches.save({"set": {PLAYBOOKS: True}})
    engine = bridge.playbooks
    run = started(engine.store, body_of(agent("t", bridge.root)))
    with monkeypatch.context() as patch:
        patch.setattr(ProfileRegistry, "permission_refusal", lambda *_asked: "auto unavailable")
        engine.advance()
        assert bridge.tmux.spawned == [] and states(engine.store, run) == {"t": "ready"}
        held = engine.store.run(run)
        assert engine.needs(held, held["steps"][0], {}) == ("held", HELD_ACCOUNT)
    engine.advance()
    assert states(engine.store, run) == {"t": "running"}


def test_an_account_with_no_room_left_starts_no_step(bridge, monkeypatch):
    bridge.switches.save({"set": {PLAYBOOKS: True}})
    pick = main_module.pick_launch_profile

    class Spent:
        def __init__(self, found) -> None:
            self.found = found

        def as_wire(self) -> dict:
            wire = self.found.as_wire()
            return {**wire, "ranking": [{**row, "spent": True} for row in wire["ranking"]]}

    monkeypatch.setattr(main_module, "pick_launch_profile", lambda *asked: Spent(pick(*asked)))
    store = bridge.playbooks.store
    run = store.run(started(store, body_of(agent("t", bridge.root))))
    bridge.playbooks.advance()
    assert bridge.tmux.spawned == [] and bridge.playbooks.needs(run, run["steps"][0], {}) == ("held", HELD_ACCOUNT)


def test_with_the_switch_off_and_in_a_handler_that_was_only_built_nothing_starts(bridge):
    assert bridge.playbooks._thread is None
    started(bridge.playbooks.store, body_of(agent("t", bridge.root)))
    bridge.playbooks.advance()  # the switch is off until the operator turns it on
    assert bridge.tmux.spawned == []


def test_tmux_that_fails_is_not_a_tmux_with_no_sessions(monkeypatch):
    def answers(returncode: int, stderr: str):
        done = subprocess.CompletedProcess([], returncode, "", stderr)
        monkeypatch.setattr(snapshot.subprocess, "run", lambda *_a, **_k: done)
        return snapshot.read_tmux_sessions()

    assert answers(0, "") == {}
    assert answers(1, "no server running on /private/tmp/tmux-501/default") == {}
    assert answers(1, "error connecting to /private/tmp/tmux-501/default (No such file or directory)") == {}
    assert answers(1, "server exited unexpectedly") is None

    def hangs(*_args, **_kwargs):
        raise subprocess.TimeoutExpired("tmux", 5)

    monkeypatch.setattr(snapshot.subprocess, "run", hangs)
    assert snapshot.read_tmux_sessions() is None


def test_the_end_of_a_turn_and_of_a_session_wake_the_engine(bridge, monkeypatch):
    woken = []
    monkeypatch.setattr(bridge.playbooks, "session_moved", lambda: woken.append(True))
    handler = object.__new__(bridge)
    handler._send_json = lambda *_answer: None

    def post(path: str, body: dict) -> None:
        raw = json.dumps(body).encode()
        handler.path, handler.rfile = path, io.BytesIO(raw)
        handler.headers = {"Origin": "http://127.0.0.1:5173", "Content-Length": str(len(raw))}

    post("/hook?session=vc-1&event=UserPromptSubmit", {"hook_event_name": "UserPromptSubmit", "prompt": "tidy"})
    handler._handle_hook()
    assert woken == []
    post("/hook?session=vc-1&event=Stop", {"hook_event_name": "Stop"})
    handler._handle_hook()
    assert woken == [True]
    post("/kill-session?session=vc-1", {})
    handler._handle_kill_session()
    assert len(woken) > 1


def test_what_a_session_holds_is_asked_from_the_first_look_on_and_not_at_the_close_alone(world):
    """To ask has the pull requests read again: one that the first answer missed is known before the minute is over."""
    finished(world, "tides")
    world.engine.advance()
    assert world.held_asked == 1
    world.holding = {"vc-1"}
    world.clock.now += 15
    world.engine.advance()
    assert after_a_minute(world) == []


def test_a_run_that_was_deleted_since_its_id_was_read_costs_its_count_and_not_the_snapshot(world):
    run = finished(world, "tides")
    with world.store.db.read() as conn:
        playbook = conn.execute("SELECT id FROM playbooks").fetchone()["id"]
    assert world.store.groups([playbook], [run])[playbook]["run"] == {"id": run, "done": 1, "total": 1}
    assert world.store.groups([playbook], ["RUN-ffffffff"]) == {playbook: {"playbook": playbook, "title": "Tidy"}}
