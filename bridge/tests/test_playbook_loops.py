"""A loop in a playbook run (`tldrack/playbooks/store.py`, A NEXT ROUND IS ONE TRANSACTION), on the engine's rack with no tmux
(`test_playbook_engine.World`): how it ends, what each round is told, what a session of an earlier round can still do, and a bridge
that is killed at every write of a next round.

The wire's own scenarios of a loop are replayed by `test_playbook_store.py` and `test_playbook_routes.py`.
"""

from __future__ import annotations

import contextlib
import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from tldrack.playbooks import store as playbook_store
from tldrack.playbooks.brief import NOT_REPEATED, brief_text
from tldrack.playbooks.store import PlaybookStore
from tldrack.playbooks.wire import check_verb
from tldrack.rack_db import RackDb
from tldrack.session_engine import START_GRACE_SECONDS

from test_playbook_cli import Steps, in_directory, steps  # noqa: F401 (a fixture)
from test_playbook_engine import Killed, World, after_a_minute, world  # noqa: F401 (a fixture)
from test_playbook_store import agent, body_of, press, refusal, started, states, you

FIX, CHECK, SHIP = "fix", "check", "ship"


def looped(world: World, *, rounds: int = 3) -> str:
    """A run of fix and check, which repeat, and of ship after them. The loop is in one directory."""
    tides = world.directory("tides")
    last = agent(CHECK, tides, FIX, again={"from": FIX, "rounds": rounds})
    return started(world.store, body_of(agent(FIX, tides), last, agent(SHIP, world.directory("moon"), CHECK)))


def says(world: World, lineage: str, verb: str, **more) -> dict:
    return world.store.verb(lineage, check_verb({"verb": verb, **more}))


def works(world: World, run: str, step: str, text: str, **more) -> str:
    """The step is started and its agent ends it, and its turn: the session that did."""
    world.engine.advance()
    lineage = world.lineage(run, step)
    says(world, lineage, "done", text=text, **more)
    world.turns(run, step, "free") if world.lineage(run, step) == lineage else idle(world, lineage)
    return lineage


def idle(world: World, lineage: str) -> None:
    """The turn of a session is over. Its step may have a later one by now."""
    world.live[lineage] = world.live[lineage]._replace(state="free")


def goes_round(world: World, run: str, n: int) -> tuple[str, str]:
    """One round that is not green."""
    return works(world, run, FIX, f"Fix {n}."), works(world, run, CHECK, f"Not green {n}.", again=True)


def loop_of(world: World, run: str) -> tuple[int, str | None]:
    [loop] = world.store.run(run)["loops"]
    assert loop["round"] == len(loop["past"]) + 1
    return loop["round"], loop["ended"]


def titles(world: World) -> list[str]:
    return [start.title.removeprefix("Step ") for start in world.starts]


# ── How a loop ends ───────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("green_in", [1, 3])
def test_a_loop_is_green_when_its_last_step_is_done(world, green_in):
    run = looped(world)
    for n in range(1, green_in):
        goes_round(world, run, n)
        assert loop_of(world, run) == (n + 1, None) and states(world.store, run)[SHIP] == "waiting"
    works(world, run, FIX, "Fixed.")
    works(world, run, CHECK, "All green.")
    assert loop_of(world, run) == (green_in, "green")
    works(world, run, SHIP, "Shipped.")
    assert world.store.run(run)["state"] == "done"
    assert titles(world) == [FIX, CHECK] * green_in + [SHIP]
    assert len({start.lineage["id"] for start in world.starts}) == len(world.starts), "each round has sessions of its own"


def test_a_loop_that_used_its_last_round_is_spent_and_what_follows_is_told(world):
    run = looped(world, rounds=2)
    goes_round(world, run, 1)
    _, last = goes_round(world, run, 2)
    assert loop_of(world, run) == (2, "spent") and states(world.store, run) == {FIX: "done", CHECK: "done", SHIP: "ready"}
    assert says(world, last, "done", text="Not green 2.", again=True)["loop"] == {"round": 2, "rounds": 2, "ended": "spent"}
    world.engine.advance()
    told = brief_text(says(world, world.lineage(run, SHIP), "brief"))
    assert "NOT GREEN after all its 2 rounds" in told and "> - Step check (done): Not green 2." in told
    works(world, run, SHIP, "Shipped.")
    assert world.store.run(run)["state"] == "done" and titles(world) == [FIX, CHECK, FIX, CHECK, SHIP]


def test_a_step_after_a_green_loop_hears_of_no_failure(world):
    run = looped(world)
    works(world, run, FIX, "Fixed.")
    works(world, run, CHECK, "All green.")
    world.engine.advance()
    assert "NOT GREEN" not in brief_text(says(world, world.lineage(run, SHIP), "brief"))


def test_a_stop_in_the_second_round_ends_the_loop_at_once(world):
    run = looped(world)
    goes_round(world, run, 1)
    world.engine.advance()
    second = world.lineage(run, FIX)
    world.store.stop({"action": "stop", "run": run, "if_rev": 1})
    assert loop_of(world, run) == (2, "stopped")
    before = world.store.run(run)
    assert refusal(says, world, second, "done", text="Fixed.").code == "run_over"
    idle(world, second)
    world.engine.advance()
    assert world.store.run(run) == before and titles(world) == [FIX, CHECK, FIX]


@pytest.mark.parametrize(("press_of", "ended"), [("done", "green"), ("skip", "stopped")])
def test_the_operator_ends_the_loop_with_its_last_step(world, press_of, ended):
    run = looped(world)
    goes_round(world, run, 1)
    works(world, run, FIX, "Fixed.")
    step = world.store.run(run)["steps"][1]
    world.store.settle(press(press_of, run, CHECK, step["rev"]))
    assert loop_of(world, run) == (2, ended)
    world.engine.advance()
    assert titles(world) == [FIX, CHECK, FIX, SHIP]


def test_a_retry_stays_in_its_round(world):
    run = looped(world)
    first, _ = goes_round(world, run, 1)
    world.engine.advance()
    lost = world.lineage(run, FIX)
    assert "started before" not in brief_text(says(world, lost, "brief")).lower()
    del world.live[lost]
    step = world.store.run(run)["steps"][0]
    world.store.retry(press("retry", run, FIX, step["rev"]), world.live)
    world.engine.advance()
    again = world.lineage(run, FIX)
    assert len({first, lost, again}) == 3 and loop_of(world, run) == (2, None)
    brief = says(world, again, "brief")
    assert (brief["attempt"], brief["loop"]["round"]) == (2, 2) and "> - Step fix (done): Fix 1." in brief_text(brief)
    assert refusal(says, world, lost, "done", text="Fixed.").code == "no_step"


# ── What each round is told ───────────────────────────────────────────────────────────────────────────────────────


def test_a_round_is_told_what_the_rounds_before_it_came_to(world):
    run = looped(world, rounds=4)
    for n in (1, 2):
        world.engine.advance()
        says(world, world.lineage(run, FIX), "caveat", text="The oven runs hot", again=n == 2)
        goes_round(world, run, n)
    world.engine.advance()
    brief = says(world, world.lineage(run, FIX), "brief")
    assert brief["loop"] == {
        "round": 3,
        "rounds": 4,
        "last": False,
        "before": [
            {"title": "Step fix", "state": "done", "result": "Fix 2."},
            {"title": "Step check", "state": "done", "result": "Not green 2."},
        ],
        "tried": [{"round": 1, "result": "Fix 1."}],
        "met": [{"text": "The oven runs hot", "again": True}],
    }
    text = brief_text(brief)
    for said in ("This is round 3 of 4.", "> - Step check (done): Not green 2.", "> - round 1: Fix 1.", NOT_REPEATED):
        assert text.splitlines().count(said) == 1, said
    assert text.count("The oven runs hot") == 1 and "ends a loop" not in text


def test_the_last_step_reads_how_to_ask_for_another_round_and_when_not_to(world):
    run = looped(world, rounds=2)
    works(world, run, FIX, "Fixed.")
    world.engine.advance()
    first = brief_text(says(world, world.lineage(run, CHECK), "brief"))
    assert "`--again`" in first and "If nothing changed since the round before, do not ask" in first
    assert "This is round" not in first and NOT_REPEATED not in first
    works(world, run, CHECK, "Not green.", again=True)
    works(world, run, FIX, "Fixed.")
    world.engine.advance()
    assert "No round follows" in brief_text(says(world, world.lineage(run, CHECK), "brief"))


def test_the_same_caveat_in_three_rounds_is_one_offer(world):
    run = looped(world)
    for n in (1, 2, 3):
        world.engine.advance()
        says(world, world.lineage(run, FIX), "caveat", text="The oven runs hot", again=n == 1)
        goes_round(world, run, n)
    works(world, run, SHIP, "Shipped.")
    offered = world.store.run(run)
    assert [(one["step"], one["text"], one["again"]) for one in world.store.learned(offered)] == [
        (FIX, "The oven runs hot", True)
    ]
    assert len(playbook_store.run_row(offered)["caveats"]) == 1


# ── The sessions of an earlier round ──────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "said",
    [
        {"verb": "brief"},
        {"verb": "sub", "text": "One part"},
        {"verb": "caveat", "text": "It drips"},
        {"verb": "sub", "n": 1, "state": "done"},
    ],
    ids=lambda said: "-".join(map(str, said)),
)
def test_a_late_verb_of_an_earlier_round_changes_nothing(world, said):
    run = looped(world)
    old = goes_round(world, run, 1)
    world.engine.advance()
    before = world.store.run(run)
    for lineage in old:
        refused = refusal(world.store.verb, lineage, check_verb(said))
        assert refused.code == "no_step" and "round 1" in str(refused)
    assert world.store.run(run) == before


def test_a_done_of_an_earlier_round_that_is_sent_again_starts_no_other_round(world):
    run = looped(world)
    _, asked = goes_round(world, run, 1)
    before = world.store.run(run)
    for text in ("Not green 1.", "Something else."):
        answer = says(world, asked, "done", text=text, again=True)
        assert (answer["result"], answer["replayed"]) == ("Not green 1.", True)
        assert answer["loop"] == {"round": 2, "rounds": 3, "ended": None}
    assert world.store.run(run) == before


def test_a_next_round_waits_for_the_turn_that_asked_for_it(world):
    """The session of round 1 is at work in the directory still: `done` is not the end of its turn."""
    run = looped(world)
    works(world, run, FIX, "Fixed.")
    world.engine.advance()
    asked = world.lineage(run, CHECK)
    says(world, asked, "done", text="Not green.", again=True)
    for _ in range(3):
        world.engine.advance()
    assert titles(world) == [FIX, CHECK] and states(world.store, run)[FIX] == "ready"
    idle(world, asked)
    world.engine.advance()
    assert titles(world) == [FIX, CHECK, FIX]


def test_the_sessions_of_every_round_are_closed(world):
    run = looped(world)
    goes_round(world, run, 1)
    works(world, run, FIX, "Fixed.")
    assert sorted(after_a_minute(world)) == ["vc-1", "vc-2", "vc-3"], "each was done, and idle"
    world.engine.advance()
    world.closes = False
    works(world, run, CHECK, "Not green.", again=True)
    world.engine.advance()
    world.store.stop({"action": "stop", "run": run, "if_rev": 1})
    closing = {"action": "close_sessions", "run": run, "if_rev": 2}
    assert world.engine.close_sessions(closing) == ([CHECK], [FIX])
    idle(world, world.lineage(run, FIX))
    assert world.engine.close_sessions(closing) == ([FIX], []) and world.live == {}


# ── Two steps side by side ────────────────────────────────────────────────────────────────────────────────────────


def test_two_steps_side_by_side_inside_a_loop(world):
    """Both are started again, and the last step waits for both in each round."""
    a, b, c = (world.directory(name) for name in ("tides", "moon", "rocks"))
    last = agent("z", c, "x", "y", again={"from": "o", "rounds": 2})
    run = started(world.store, body_of(agent("o", c), agent("x", a, "o"), agent("y", b, "o"), last))
    for n in (1, 2):
        works(world, run, "o", "Opened.")
        works(world, run, "x", "x is done.")
        world.engine.advance()
        assert states(world.store, run)["z"] == "waiting" and states(world.store, run)["y"] == "running"
        works(world, run, "y", "y is done.")
        works(world, run, "z", "So far.", again=n == 1)
    assert titles(world) == ["o", "x", "y", "z"] * 2 and world.store.run(run)["state"] == "done"


def test_no_other_round_while_a_step_of_the_loop_is_still_at_work(world):
    """The operator skipped a step before what it follows was done, so the last one began beside the first."""
    a, b = world.directory("tides"), world.directory("moon")
    last = agent(CHECK, b, "look", again={"from": FIX, "rounds": 3})
    run = started(world.store, body_of(agent(FIX, a), you("look", FIX), last))
    world.engine.advance()
    world.store.settle(press("skip", run, "look", 1))
    world.engine.advance()
    asks = world.lineage(run, CHECK)
    refused = refusal(says, world, asks, "done", text="Not green.", again=True)
    assert refused.code == "bad_state" and refused.reply()["steps"] == [FIX] and "once it is" in str(refused)
    works(world, run, FIX, "Fixed.")
    assert says(world, asks, "done", text="Not green.", again=True)["loop"]["round"] == 2


# ── A bridge that is killed ───────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("moment", ["before", "after"])
def test_a_bridge_killed_at_any_write_of_a_run_starts_each_step_of_each_round_once(tmp_path, monkeypatch, moment):
    """Once for each write that a whole run makes: the bridge ends just before it, or just after. Its agents ask again."""
    whole = RackDb.write

    def runs(root: Path, dies_at: int) -> tuple[World, str, int]:
        root.mkdir()
        world, writes = World(root), 0
        run = looped(world)

        @contextlib.contextmanager
        def counted(db):
            nonlocal writes
            writes += 1
            mine = writes
            if mine == dies_at and moment == "before":
                raise Killed
            with whole(db) as conn:
                yield conn
            if mine == dies_at:
                raise Killed

        def survives(call):
            try:
                return call()
            except Killed:
                world.bridge()
                world.engine.advance()
                world.pass_time(START_GRACE_SECONDS)
                return call()

        with monkeypatch.context() as patched:
            patched.setattr(RackDb, "write", counted)
            for step, more in ((FIX, {}), (CHECK, {"again": True}), (FIX, {}), (CHECK, {}), (SHIP, {})):
                survives(lambda: world.engine.advance())
                lineage = world.lineage(run, step)
                survives(lambda lineage=lineage, more=more: says(world, lineage, "done", text="Said.", **more))
                idle(world, lineage)
        return world, run, writes

    _, _, writes = runs(tmp_path / "whole", 0)
    assert writes > 10
    for dies_at in range(1, writes + 1):
        world, run, _ = runs(tmp_path / str(dies_at), dies_at)
        assert titles(world) == [FIX, CHECK, FIX, CHECK, SHIP], dies_at
        assert loop_of(world, run) == (2, "green") and world.store.run(run)["state"] == "done", dies_at


def test_a_process_killed_at_any_statement_of_a_next_round_leaves_the_round_or_the_next_one(world, tmp_path):
    """Real processes: each ends at another statement of the one transaction, the last of them at its COMMIT."""
    run = looped(world)
    world.engine.advance()
    says(world, world.lineage(run, FIX), "sub", text="One part")
    says(world, world.lineage(run, FIX), "caveat", text="It drips")
    works(world, run, FIX, "Fixed.")
    world.engine.advance()
    asked, before = world.lineage(run, CHECK), world.store.run(run)
    script = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "from tldrack import rack_db\n"
        "from tldrack.playbooks.store import PlaybookStore\n"
        "db, left = rack_db.RackDb(Path(sys.argv[1])), [int(sys.argv[3])]\n"
        "with db.read():\n"
        "    pass\n"
        "def seen(sql):\n"
        "    if sql.split()[0] in ('INSERT', 'UPDATE', 'DELETE', 'COMMIT'):\n"
        "        left[0] -= 1\n"
        "        if left[0] == 0:\n"
        "            os._exit(9)\n"
        "[(_, conn)] = db._kept\n"
        "conn.set_trace_callback(seen)\n"
        "PlaybookStore(db).verb(sys.argv[2], {'verb': 'done', 'text': 'Not green.', 'again': True})\n"
    )
    with contextlib.closing(sqlite3.connect(tmp_path / "rack.sqlite")) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    ended: list[int] = []
    while 0 not in ended:
        first = len(ended) + 1
        copies = {n: tmp_path / f"killed-{n}.sqlite" for n in range(first, first + 6)}
        for copy in copies.values():
            shutil.copy(tmp_path / "rack.sqlite", copy)
        killed = [subprocess.Popen([sys.executable, "-c", script, str(copy), asked, str(n)]) for n, copy in copies.items()]
        ended += [one.wait(60) for one in killed]
        for code, copy in zip(ended[first - 1 :], copies.values(), strict=True):
            store = PlaybookStore(RackDb(copy), clock=world.clock)
            if code:
                assert code == 9 and store.run(run) == before
            else:
                assert store.run(run)["loops"][0]["round"] == 2
            store.verb(asked, {"verb": "done", "text": "Not green.", "again": True})  # asked again, as an agent does
            assert store.run(run)["loops"][0]["round"] == 2 and states(store, run) == {
                FIX: "ready",
                CHECK: "waiting",
                SHIP: "waiting",
            }
    assert ended.index(0) >= 8, "it died at each statement before the one that ended"


# ── A run with no loop, and the room a loop has ───────────────────────────────────────────────────────────────────


def test_a_run_with_no_loop_writes_what_it_always_did(world):
    run = started(world.store, body_of(agent(FIX, world.directory("tides")), agent(SHIP, world.directory("moon"), FIX)))
    works(world, run, FIX, "Fixed.")
    world.engine.advance()
    brief = says(world, world.lineage(run, SHIP), "brief")
    answer = says(world, world.lineage(run, SHIP), "done", text="Shipped.")
    assert "loop" not in brief and "spent" not in brief["before"][0] and set(answer) == {"result", "open", "replayed"}
    assert "loops" not in world.store.run(run)
    with RackDb(world.root / "rack.sqlite").read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM playbook_rounds").fetchone()[0] == 0
        rows = conn.execute("SELECT spent, state, rev, attempt FROM playbook_run_steps ORDER BY ord").fetchall()
    assert [tuple(row) for row in rows] == [(None, "done", 4, 1), (None, "done", 5, 1)]


def test_a_run_has_room_from_its_start_for_the_results_of_every_round(world):
    def held() -> int:
        with RackDb(world.root / "rack.sqlite").read() as conn:
            return conn.execute(f"SELECT {playbook_store._HELD}").fetchone()[0]

    run = looped(world)
    counted = held()
    for n in (1, 2, 3):
        goes_round(world, run, n)
    works(world, run, SHIP, "Shipped.")
    assert held() == counted, "no end and no next round asks for room"


def test_the_sessions_of_earlier_rounds_are_known_as_steps_of_a_playbook(world):
    """session_tell.py asks: such a session is no step's now, and still takes no message."""
    run = looped(world)
    first = works(world, run, FIX, "Fixed.")
    checked = works(world, run, CHECK, "Not green.", again=True)
    world.engine.advance()
    assert world.store.lineages() == {first, checked, world.lineage(run, FIX)}


# ── At the command line ───────────────────────────────────────────────────────────────────────────────────────────


def test_done_again_at_the_command_line(steps):
    last = in_directory(steps, CHECK, again={"from": CHECK, "rounds": 2})
    run = steps.run(last, in_directory(steps, SHIP, CHECK))
    assert "`--again`" in steps.says("rs-dev-a", "brief").stdout
    asked = steps.says("rs-dev-a", "done", "Not green.", "--again")
    assert (asked.exit_code, asked.stdout) == (
        0,
        "done: Not green.\nthe loop is in round 2 of 2, with new sessions: this one is finished\n",
    )
    assert "engine" in steps.woken
    late = steps.says("rs-dev-a", "sub", "One part")
    assert late.exit_code != 0 and "nothing more to do here" in late.stderr
    # The session of round 1 has no turn that this rack knows to be over, so it leaves.
    del steps.live["rs-dev-a"]
    steps.engine.advance()
    assert "This is round 2 of 2." in steps.says("rs-dev-b", "brief").stdout
    spent = steps.says("rs-dev-b", "done", "Still not green.", "--again")
    assert spent.stdout.splitlines()[1] == "the loop ended after all its 2 rounds, not green"
    steps.engine.advance()
    assert "NOT GREEN after all its 2 rounds" in steps.says("rs-dev-c", "brief").stdout
    refused = steps.says("rs-dev-c", "done", "Shipped.", "--again")
    assert refused.exit_code != 0 and "finish it without `--again`" in refused.stderr
    green = steps.says("rs-dev-c", "done", "Shipped.")
    assert green.stdout == "done: Shipped.\n" and steps.store.run(run)["state"] == "done"


def test_show_says_which_round_a_loop_is_in(steps):
    run = steps.run(in_directory(steps, CHECK, again={"from": CHECK, "rounds": 2}))
    steps.says("rs-dev-a", "done", "Not green.", "--again")
    shown = steps.says("rs-dev-a", "show", steps.store.run(run)["playbook"], "--run")
    assert shown.exit_code == 0, shown.stderr
    said = json.dumps(json.loads(shown.stdout))
    assert '"loops": [{"step": "check", "round": 2, "rounds": 2, "ended": null}]' in said


def test_each_round_keeps_the_file_it_delivered(steps, monkeypatch):
    delivered: list[str] = []

    class Canvas:
        def deliver_artifact(self, name, path, headers):
            delivered.append(path)
            receipt = {"key": "12-1234", "id": f"{len(delivered)}" * 24, "revision": "b" * 64}
            return 200, {"key": receipt["key"], "artifact": {**receipt, "path": path}}

    monkeypatch.setattr(steps.rack.handler, "plugins", {"agent-canvas": Canvas()})
    run = steps.run(in_directory(steps, CHECK, artifact="Comparison", again={"from": CHECK, "rounds": 2}))
    first = ("done", "Not green.", "--artifact", "/srv/one.html", "--again")
    assert "round 2 of 2" in steps.says("rs-dev-a", *first).stdout
    assert "done already" in steps.says("rs-dev-a", *first).stdout and len(delivered) == 1, "sent again, it delivers nothing"
    del steps.live["rs-dev-a"]
    steps.engine.advance()
    assert "ended in round 2 of 2, green" in steps.says("rs-dev-b", "done", "Green.", "--artifact", "/srv/two.html").stdout
    kept = steps.store.run(run)
    assert [one["delivery"]["id"][0] for one in (kept["loops"][0]["past"][0]["steps"][0], kept["steps"][0])] == ["1", "2"]
