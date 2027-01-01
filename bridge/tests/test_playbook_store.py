"""The playbooks' store (`tldrack/playbooks/store.py`): the wire's exchange replayed step for step, a step that is claimed
once whoever asks at once, one result of two presses, directories nobody shares, runs that outlive a bridge, history that
nothing can edit, caps that refuse and never evict, and a rack.sqlite from before the store that migrates in place."""

from __future__ import annotations

import copy
import json
import os
import sqlite3
from dataclasses import replace
import subprocess
import sys
import threading
from collections import defaultdict
from itertools import count
from pathlib import Path

import pytest
from test_findings import HeldDb
from test_playbook_wire import EXCHANGE, SCENARIOS, numbered
from test_shared_memory import Clock

from tldrack import rack_db
from tldrack.findings import compact_json
from tldrack.playbooks import store as playbook_store
from tldrack.playbooks import wire
from tldrack.playbooks.store import PlaybookRefused, PlaybookStore, run_row
from tldrack.rack_db import RackDb

T0 = 1_900_000_000
#: Scenarios of what this store does not hold: the skills on disk.
NOT_HERE = {"The skills of a directory"}
REPLAYED = [name for name in SCENARIOS if name not in NOT_HERE]
TABLES = (
    "playbooks",
    "playbook_revisions",
    "playbook_runs",
    "playbook_run_steps",
    "playbook_sub_steps",
    "playbook_caveats",
    "playbook_rounds",
    "playbook_drafts",
)


class Rack:
    """An invented rack: its file, its directories, and stores that open it as another bridge would."""

    def __init__(self, root: Path) -> None:
        self.path, self.root = root / "rack.sqlite", root
        self.clock, self.ids = Clock(T0), defaultdict(lambda: count(1))

    def store(self, db: RackDb | None = None, **more) -> PlaybookStore:
        return PlaybookStore(db or RackDb(self.path), clock=self.clock, new_id=self.new_id, **more)

    def new_id(self, prefix: str) -> str:
        return f"{prefix}-{next(self.ids[prefix]):08d}"

    def directory(self, name: str) -> str:
        made = self.root / name
        made.mkdir(exist_ok=True)
        return str(made)

    def rows(self) -> list[tuple]:
        """Every stored row: what "nothing was stored" is checked against."""
        with RackDb(self.path).read() as conn:
            return [tuple(row) for table in TABLES for row in conn.execute(f"SELECT * FROM {table}")]


@pytest.fixture
def rack(tmp_path: Path) -> Rack:
    return Rack(tmp_path)


def body_of(*steps: dict, title: str = "Tidy") -> dict:
    return wire.check_body({"format": wire.PLAYBOOK_FORMAT, "title": title, "steps": list(steps)})


def agent(name: str, directory: str, *after: str, **more) -> dict:
    written = {"id": name, "kind": "agent", "title": f"Step {name}", "directory": directory, "instruction": "Tidy it."}
    return {**written, "after": list(after), **more}


def you(name: str, *after: str) -> dict:
    return {"id": name, "kind": "you", "title": f"Step {name}", "after": list(after)}


def saved(store: PlaybookStore, body: dict) -> str:
    return store.save({"action": "save", "if_rev": 0, "body": body})["id"]


def save(store: PlaybookStore, playbook: str, if_rev: int, body: dict) -> dict:
    return store.save({"action": "save", "id": playbook, "if_rev": if_rev, "body": body})


def directories(body: dict) -> list[str]:
    return [step["directory"] for step in body["steps"] if step["kind"] == "agent"]


def started(store: PlaybookStore, body: dict) -> str:
    """A new playbook with a run of it: the run's id."""
    return store.start_run({"action": "run", "id": saved(store, body), "if_rev": 1}, directories(body)).run["id"]


def undo(playbook: str, if_rev: int, to: int) -> dict:
    return wire.check_action({"action": "undo", "id": playbook, "if_rev": if_rev, "to": to})


def press(action: str, run: str, step: str, if_rev: int, **more) -> dict:
    return {"action": action, "run": run, "step": step, "if_rev": if_rev, **more}


def at_work(store: PlaybookStore, run: str):
    """The next step of a run, with its session there."""
    claimed = store.claim_ready(run)
    assert claimed is not None and store.up(claimed.lineage).changed
    return claimed


def states(store: PlaybookStore, run: str) -> dict[str, str]:
    return {step["step"]: step["state"] for step in store.run(run)["steps"]}


def refusal(call, *args, **more) -> PlaybookRefused:
    with pytest.raises(PlaybookRefused) as refused:
        call(*args, **more)
    return refused.value


# ── The wire's exchange, replayed against the store ───────────────────────────────────────────────────────────────


class Replay:
    """A store with what the exchange keeps outside of it: the live sessions, their questions, and why a step is held."""

    def __init__(self, rack: Rack, reopened: bool) -> None:
        self.rack, self.reopened, self.lineages = rack, reopened, []
        self.store = self.open()
        self.live, self.questions, self.holds = {}, {}, {}
        #: The session DESCRIBE IT gets, None when no account can start one.
        self.starts: str | None = None
        self.saved = [row["path"] for row in EXCHANGE["world"]["directories"]]

    def open(self) -> PlaybookStore:
        return self.rack.store(new_lineage=lambda: self.lineages.pop())

    def sees(self, sessions: list[dict]) -> None:
        before, self.live = self.live, {session["lineage"]: session for session in sessions}
        for lineage in list(self.questions):
            doing = self.live.get(lineage, {}).get("doing")
            if doing is None or (doing == "working" and before.get(lineage, {}).get("doing") != "working"):
                del self.questions[lineage]

    def needs(self, run: dict, step: dict) -> tuple[str | None, str | None]:
        """What a step waits for, as `reference-playbooks.ts` `needs` has it."""
        if run["state"] != "open" or step["state"] not in ("ready", "running"):
            return None, None
        if step["state"] == "ready":
            if next(one for one in run["body"]["steps"] if one["id"] == step["step"])["kind"] == "you":
                return "you", None
            why = self.holds.get((run["id"], step["step"]))
            return ("held", why) if why is not None else (None, None)
        session = self.live.get(step["lineage"])
        if session is None:
            return "gone", None
        if session["doing"] == "asks" or step["lineage"] in self.questions:
            return "asks", self.questions.get(step["lineage"])
        return ("stopped" if session["doing"] == "idle" else None), None

    def dressed(self, run: dict | None) -> dict | None:
        """A stored run as a reply has it."""
        if run is None:
            return None
        steps = []
        for step in run["steps"]:
            needs, line = self.needs(run, step)
            lineage = step["lineage"]
            session = {"lineage": lineage, "name": self.live.get(lineage, {}).get("name")} if lineage else None
            bare = {name: value for name, value in step.items() if name != "lineage"}
            steps.append({**bare, "needs": needs, "line": line, "session": session})
        return {**run, "steps": steps, "learned": self.store.learned(run)}

    def row(self, run: dict) -> dict:
        row = run_row(run)
        steps = zip(row["steps"], run["steps"], strict=True)
        return {**row, "steps": [{**one, "needs": self.needs(run, step)[0]} for one, step in steps]}

    def missing(self, body: dict) -> list[dict]:
        skills = {path: {one["name"] for one in listed} for path, listed in EXCHANGE["world"]["skills"].items()}
        return [
            {"step": step["id"], "skill": skill}
            for step in body["steps"]
            for skill in step.get("skills", [])
            if skill not in skills.get(step["directory"], ())
        ]

    def act(self, said: dict) -> dict:
        action = wire.check_action(said)
        kind = action["action"]
        if kind == "discard":
            self.store.discard(action)
            return {}
        if kind == "delete":
            at_work = {at for at, one in self.live.items() if one["doing"] != "idle" or at in self.questions}
            self.store.delete(action, at_work)
            return {}
        if kind == "describe":
            if "id" in action:
                self.store.changeable(action["id"], action["if_rev"])
            if action["directory"] not in self.saved:
                raise PlaybookRefused("unknown_directory", "not a saved one")
            if self.starts is None:
                raise PlaybookRefused("cannot_start", "no account")
            return {"session": self.starts, "directory": action["directory"]}
        if kind == "join":
            return {"run": self.dressed(self.store.join(action, self.saved))}
        if kind in ("save", "archive", "undo", "keep", "accept"):
            return {"playbook": getattr(self.store, kind)(action)}
        if kind == "run":
            run, replayed = self.store.start_run(action, self.saved)
            return {"run": self.dressed(run), "replayed": replayed, "missing": self.missing(run["body"])}
        if kind == "close_sessions":
            there = [one for one in self.store.sessions_left(action) if one.lineage in self.live]
            idle = [one for one in there if self.live[one.lineage]["doing"] == "idle"]
            left = [one.step for one in there if one not in idle]
            for one in idle:
                del self.live[one.lineage]
            return {"closed": [one.step for one in idle if one.step not in left], "left": left}
        if kind == "retry":
            return {"run": self.dressed(self.store.retry(action, self.live))}
        return {"run": self.dressed(self.store.stop(action) if kind == "stop" else self.store.settle(action))}

    def read(self, query: str) -> dict:
        read = wire.read_request(query)
        if "run" in read:
            return {"run": self.dressed(self.store.run(read["run"]))}
        if "runs" in read:
            return self.store.past_runs(read)
        if "draft" in read:
            return {"draft": self.store.draft(read["draft"])}
        if "id" in read:
            return self.store.version(read) if "rev" in read else self.store.detail(read)
        listed = self.store.listing(read)
        rows = [self.row(run) for run in listed["runs"]]
        return {**listed, "runs": rows, "writers": [], "directories": EXCHANGE["world"]["directories"]}

    def verb(self, step: dict) -> dict:
        lineage = EXCHANGE["sessions"].get(step["as"], {}).get("lineage")
        for n in range(step.get("times", 1)):
            said = wire.check_verb(numbered(step["verb"], n + 1) if "times" in step else step["verb"])
            answer = self.store.verb(lineage, said)
        if said["verb"] == "ask":
            self.questions[lineage] = said["text"]
        return {"ok": True, **answer}

    def claim(self, asked: dict) -> dict:
        self.lineages = [asked["lineage"]]
        claimed = self.store.claim_ready(asked["run"], asked.get("busy", ()))
        if claimed is None:
            return {"step": None}
        assert claimed.lineage == asked["lineage"]
        self.holds.pop((claimed.run, claimed.step), None)
        return {"step": claimed.step}

    def answer(self, step: dict) -> tuple[int, dict | None]:
        if self.reopened:
            self.store = self.open()
        try:
            if "act" in step:
                self.starts = step.get("starts")
                return 200, {"ok": True, **self.act(step["act"])}
            if "verb" in step:
                return 200, self.verb(step)
            if "propose" in step:
                said = wire.check_propose(step["propose"])
                return 200, {"ok": True, "draft": self.store.propose(said, EXCHANGE["sessions"].get(step["as"]), self.saved)}
            if "read" in step:
                return 200, self.read(step["read"])
            if "claim" in step:
                return 200, self.claim(step["claim"])
            if "start" in step:
                arrived = getattr(self.store, step["start"]["event"])(step["start"]["lineage"])
                assert arrived.changed
                return 200, {"run": arrived.run, "step": arrived.step, "state": arrived.state}
            if "row" in step:
                return 200, {"playbook": self.store.session_row(step["row"])}
        except PlaybookRefused as refused:
            reply = refused.reply()
            return refused.status, {**reply, **({"run": self.dressed(reply["run"])} if "run" in reply else {})}
        if "live" in step:
            self.sees(step["live"])
        elif "hears" in step:
            self.questions[step["hears"]["lineage"]] = step["hears"]["line"]
        else:
            self.holds[step["hold"]["run"], step["hold"]["step"]] = step["hold"]["line"]
        return 200, None


@pytest.mark.parametrize("reopened", [False, True], ids=["one bridge", "a restart before every step"])
@pytest.mark.parametrize("name", REPLAYED)
def test_the_wire_exchange_replays_against_the_store(rack, name, reopened):
    """Every status and every reply, field for field, but for a refusal's wording."""
    replay = Replay(rack, reopened)
    for step in SCENARIOS[name]:
        rack.clock.now = step["at"]
        expected = copy.deepcopy(step["reply"])
        if expected is not None and expected.get("code") in ("off", "not_operator"):
            continue  # what the routes answer before the store is asked
        before = rack.rows()
        status, reply = replay.answer(step)
        if expected is None:
            assert reply is None
            continue
        if status != 200:
            assert reply.pop("error") and expected.pop("error")
            assert rack.rows() == before, f"{step['note']}: a refusal stores nothing"
        assert (status, reply) == (step["status"], expected), step["note"]


def test_what_is_not_replayed_is_named_and_the_rest_covers_the_store():
    assert set(SCENARIOS) >= NOT_HERE and len(REPLAYED) == len(SCENARIOS) - len(NOT_HERE)
    steps = [step for name in REPLAYED for step in SCENARIOS[name]]
    acts = {step["act"]["action"] for step in steps if "act" in step}
    assert acts == {*wire.PLAYBOOK_ACTIONS, *wire.PLAYBOOK_DRAFT_ACTIONS}
    assert {step["verb"]["verb"] for step in steps if "verb" in step} == set(wire.PLAYBOOK_VERBS)


# ── Two at once ───────────────────────────────────────────────────────────────────────────────────────────────────


def race(rack: Rack, first, second) -> tuple[object, object]:
    """`first(store)` stops just before its COMMIT; `second(store)` starts meanwhile on a store of its own and must wait."""
    held, results = HeldDb(rack.path), {}

    def run(name, call, store):
        try:
            results[name] = call(store)
        except PlaybookRefused as refused:
            results[name] = refused

    one = threading.Thread(target=run, args=("one", first, rack.store(held)))
    one.start()
    assert held.inside.wait(10)
    two = threading.Thread(target=run, args=("two", second, rack.store()))
    two.start()
    two.join(0.3)
    assert two.is_alive(), "the second writer waits for the first one's transaction"
    held.release.set()
    one.join(10)
    two.join(10)
    return results["one"], results["two"]


def test_two_claims_at_once_take_a_step_once(rack):
    run = started(rack.store(), body_of(agent("S1", rack.directory("a"))))
    first, second = race(rack, lambda s: s.claim_ready(run), lambda s: s.claim_ready(run))
    assert first.step == "S1" and second is None
    (step,) = rack.store().run(run)["steps"]
    assert (step["lineage"], step["attempt"], step["rev"]) == (first.lineage, 1, 2)


def test_two_claims_at_once_take_two_steps_when_there_are_two(rack):
    run = started(rack.store(), body_of(agent("S1", rack.directory("a")), agent("S2", rack.directory("b"))))
    first, second = race(rack, lambda s: s.claim_ready(run), lambda s: s.claim_ready(run))
    assert (first.step, second.step) == ("S1", "S2") and first.lineage != second.lineage


def test_many_bridges_claiming_at_once_start_each_step_once(rack):
    """Eight stores, each a process of its own as far as the file can tell, on two runs that share a directory."""
    store = rack.store()
    shared = rack.directory("shared")
    runs = [
        started(store, body_of(agent("S1", shared), agent("S2", shared), agent("S3", rack.directory("own")))),
        started(store, body_of(agent("S1", shared))),
    ]
    gate, claimed = threading.Barrier(8), []

    def claim(run: str) -> None:
        mine = rack.store()
        gate.wait(10)
        for _ in range(4):
            found = mine.claim_ready(run)
            if found is not None:
                claimed.append(found)

    threads = [threading.Thread(target=claim, args=(runs[n % 2],)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert sorted(Path(one.directory).name for one in claimed) == ["own", "shared"]
    assert len({one.lineage for one in claimed}) == 2


@pytest.mark.parametrize("one, other, state", [("done", "skip", "done"), ("skip", "done", "skipped")])
def test_done_and_skip_at_one_rev_give_one_end(rack, one, other, state):
    run = started(rack.store(), body_of(you("S1"), you("S2", "S1")))
    settled, refused = race(rack, lambda s: s.settle(press(one, run, "S1", 1)), lambda s: s.settle(press(other, run, "S1", 1)))
    assert [step["state"] for step in settled["steps"]] == [state, "ready"]
    assert refused.code == "stale_rev" and refused.reply()["run"] == settled == rack.store().run(run)


def test_the_agents_done_and_the_operators_skip_at_once_give_one_end(rack):
    store = rack.store()
    run = started(store, body_of(agent("S1", rack.directory("a"))))
    lineage = at_work(store, run).lineage
    done, refused = race(
        rack,
        lambda s: s.verb(lineage, {"verb": "done", "text": "Tidied."}),
        lambda s: s.settle(press("skip", run, "S1", 3)),
    )
    assert done["result"] == "Tidied." and refused.code == "stale_rev"
    over = store.run(run)
    assert (over["state"], over["steps"][0]["state"], over["steps"][0]["by"]) == ("done", "done", "agent")


def test_run_pressed_twice_at_once_starts_one_run(rack):
    body = body_of(agent("S1", rack.directory("a")))
    playbook = saved(rack.store(), body)
    action = {"action": "run", "id": playbook, "if_rev": 1, "note": "Slowly."}
    first, second = race(rack, *[lambda s: s.start_run(action, directories(body))] * 2)
    assert (first.replayed, second.replayed) == (False, True) and first.run == second.run


def test_only_distinct_parallel_starts_overlap_and_the_list_keeps_one_book(rack):
    body = wire.check_body({**body_of(you("S1")), "parallel": True})
    book = saved(rack.store(), body)
    action = wire.check_action({"action": "run", "id": book, "if_rev": 1, "request_id": "first"})
    first, second = race(rack, lambda s: s.start_run(action, []), lambda s: s.start_run({**action, "request_id": "second"}, []))
    store = rack.store()
    assert not first.replayed and not second.replayed and first.run["id"] != second.run["id"]
    assert store.start_run(action, []).replayed
    assert refusal(store.start_run, {**action, "note": "changed"}, []).code == "run_open"
    listing = store.listing({"show": "live"})
    assert [row["open_run"] for row in listing["playbooks"]] == [second.run["id"]]
    assert [run_row(run)["request_id"] for run in listing["runs"]] == ["second", "first"]
    assert refusal(store.archive, {"action": "archive", "id": book, "if_rev": 1}).code == "run_open"
    store.stop({"action": "stop", "run": second.run["id"], "if_rev": 1})
    assert store.detail({"id": book})["playbook"]["open_run"] == first.run["id"]
    assert refusal(store.delete, {"action": "delete", "id": book, "if_rev": 1}, ()).code == "run_open"
    save(store, book, 1, {**body, "parallel": False})
    assert refusal(store.start_run, {**action, "request_id": "third", "if_rev": 2}, []).code == "run_open"


def test_no_parallel_start_beside_a_single_run_even_after_an_edit(rack):
    store = rack.store()
    body = body_of(you("S1"))
    book = saved(store, body)
    action = {"action": "run", "id": book, "if_rev": 1}
    store.start_run(action, [])
    assert refusal(store.start_run, {**action, "request_id": "second"}, []).code == "run_open"
    save(store, book, 1, {**body, "parallel": True})
    assert refusal(store.start_run, {**action, "if_rev": 2, "request_id": "third"}, []).code == "run_open"


def test_a_stop_and_a_claim_at_once_never_start_a_step_of_a_stopped_run(rack):
    run = started(rack.store(), body_of(agent("S1", rack.directory("a"))))
    stopped, claimed = race(rack, lambda s: s.stop({"action": "stop", "run": run, "if_rev": 1}), lambda s: s.claim_ready(run))
    assert stopped["state"] == "stopped" and claimed is None


def test_two_saves_at_one_rev_keep_one(rack):
    playbook = saved(rack.store(), body_of(you("S1")))
    kept, refused = race(
        rack,
        lambda s: save(s, playbook, 1, body_of(you("S1"), title="One")),
        lambda s: save(s, playbook, 1, body_of(you("S1"), title="Other")),
    )
    assert kept["body"]["title"] == "One"
    assert refused.code == "stale_rev" and refused.reply()["playbook"] == kept


# ── A step is started once, whenever the bridge stops ─────────────────────────────────────────────────────────────


def test_a_claim_outlives_the_bridge_and_is_not_made_again(rack):
    body = body_of(agent("S1", rack.directory("a")), agent("S2", rack.directory("b"), "S1"))
    run = started(rack.store(), body)
    claimed = rack.store().claim_ready(run)
    again = rack.store()  # another bridge, on the same file
    assert again.claim_ready(run) is None
    (found,) = again.open_runs()
    assert found == again.run(run) and found["body"] == body
    assert [(step["state"], step["lineage"]) for step in found["steps"]] == [("starting", claimed.lineage), ("waiting", None)]
    assert again.up(claimed.lineage) == (run, "S1", "running", True)
    assert rack.store().claim_ready(run) is None


def test_a_session_that_never_came_gives_its_step_back_once(rack):
    store = rack.store()
    run = started(store, body_of(agent("S1", rack.directory("a"))))
    first = store.claim_ready(run)
    assert store.lost(first.lineage) == (run, "S1", "ready", True)
    assert store.lost(first.lineage) is None and store.up(first.lineage) is None, "that session holds nothing now"
    second = store.claim_ready(run)
    assert (second.step, second.attempt) == ("S1", 2) and second.lineage != first.lineage
    assert refusal(store.verb, first.lineage, {"verb": "brief"}).code == "no_step"


def test_a_session_that_was_seen_is_not_lost(rack):
    """The engine gives up on a session at the moment it says its first word: the word wins, whichever comes first."""
    store = rack.store()
    run = started(store, body_of(agent("S1", rack.directory("a"))))
    lineage = store.claim_ready(run).lineage
    _, lost = race(rack, lambda s: s.verb(lineage, {"verb": "brief"}), lambda s: s.lost(lineage))
    assert lost == (run, "S1", "running", False)
    assert store.up(lineage) == (run, "S1", "running", False)
    assert store.claim_ready(run) is None


def test_a_killed_process_leaves_all_of_a_claim_or_nothing(rack):
    """A real process that dies inside the transaction of a claim, after the step was written and before the COMMIT."""
    run = started(rack.store(), body_of(agent("S1", rack.directory("a"))))
    script = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "from tldrack.playbooks import store\n"
        "from tldrack.rack_db import RackDb\n"
        "move = store._move\n"
        "def dies(*args, **more):\n"
        "    move(*args, **more)\n"
        "    os._exit(9)\n"
        "store._move = dies\n"
        "store.PlaybookStore(RackDb(Path(sys.argv[1]))).claim_ready(sys.argv[2])\n"
    )
    died = subprocess.run([sys.executable, "-c", script, str(rack.path), run], capture_output=True, text=True, timeout=60)
    assert died.returncode == 9, died.stderr
    assert states(rack.store(), run) == {"S1": "ready"}
    assert rack.store().claim_ready(run).attempt == 1


# ── Directories ───────────────────────────────────────────────────────────────────────────────────────────────────


def test_two_steps_of_one_directory_are_never_both_claimed(rack):
    store, shared = rack.store(), rack.directory("a")
    run = started(store, body_of(agent("S1", shared), agent("S2", shared)))
    other = started(store, body_of(agent("S1", shared)))
    lineage = at_work(store, run).lineage
    assert store.claim_ready(run) is None and store.claim_ready(other) is None
    store.verb(lineage, {"verb": "done", "text": "Tidied."})
    assert store.claim_ready(other).step == "S1"
    assert store.claim_ready(run) is None


@pytest.mark.parametrize("spelled", ["link", "a/", "a/../a", "./a"])
def test_one_directory_by_another_name_is_the_same_one(rack, spelled):
    store, real = rack.store(), rack.directory("a")
    (rack.root / "link").symlink_to(real)
    other = f"{rack.root}/{spelled}"
    run = started(store, body_of(agent("S1", real), agent("S2", other)))
    assert store.claim_ready(run).directory == os.path.realpath(real)
    assert store.claim_ready(run) is None
    second = started(store, body_of(agent("S1", rack.directory("b"))))
    assert store.claim_ready(second, [f"{rack.root}/b/."]) is None, "what the engine calls busy is read the same way"


def test_a_saved_directory_is_known_by_its_real_path(rack):
    store, real = rack.store(), rack.directory("a")
    (rack.root / "link").symlink_to(real)
    playbook = saved(store, body_of(agent("S1", str(rack.root / "link"))))
    action = {"action": "run", "id": playbook, "if_rev": 1}
    assert refusal(store.start_run, action, [rack.directory("b")]).reply()["steps"] == ["S1"]
    assert store.start_run(action, [real]).run["state"] == "open"


def test_a_stopped_run_lets_go_of_its_directories(rack):
    """Its session may still be at work there: that is the engine's to say, with `busy_directories`."""
    store, shared = rack.store(), rack.directory("a")
    run, other = started(store, body_of(agent("S1", shared))), started(store, body_of(agent("S1", shared)))
    lineage = at_work(store, run).lineage
    store.stop({"action": "stop", "run": run, "if_rev": 1})
    assert states(store, run) == {"S1": "running"}
    assert store.sessions_left({"action": "close_sessions", "run": run, "if_rev": 2}) == [("S1", lineage, T0)]
    assert store.claim_ready(other, [shared]) is None
    assert store.claim_ready(other).step == "S1"


# ── A run ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_run_keeps_the_body_it_ran_after_ten_edits(rack):
    store, body = rack.store(), body_of(you("S1"))
    run = started(store, body)
    playbook = store.run(run)["playbook"]
    for n in range(10):
        save(store, playbook, n + 1, body_of(you("S1"), title=f"Edit {n}"))
    assert store.run(run)["body"] == body
    versions = store.detail({"id": playbook})["versions"]
    assert [version["rev"] for version in versions] == [11, 1], "the version it ran is pinned, and the edits after it are one"
    assert store.version({"id": playbook, "rev": 1})["version"]["body"] == body


def test_a_run_keeps_its_body_through_edits_far_apart_and_an_undo(rack):
    store, body = rack.store(), body_of(you("S1"), you("S2", "S1"))
    run = started(store, body)
    playbook = store.run(run)["playbook"]
    for n in range(10):
        rack.clock.now += wire.PLAYBOOK_FOLD_SECONDS
        save(store, playbook, n + 1, body_of(you("S1"), title=f"Edit {n}"))
    assert store.undo(undo(playbook, 11, 1))["body"] == body
    assert [one["rev"] for one in store.detail({"id": playbook})["versions"]] == list(range(12, 0, -1))
    for step in ("S1", "S2"):
        kept = store.run(run)
        assert (kept["body"], kept["playbook_rev"]) == (body, 1)
        store.settle(press("done", run, step, 1 if step == "S1" else 2))
    assert (store.run(run)["state"], store.run(run)["body"]) == ("done", body)


def test_a_skipped_chain_ends_the_run_and_a_new_one_can_start(rack):
    store = rack.store()
    run = started(store, body_of(you("S1"), you("S2", "S1"), you("S3", "S2")))
    for n, step in enumerate(("S3", "S1", "S2")):
        rack.clock.now = T0 + n
        store.settle(press("skip", run, step, 2 if step == "S2" else 1))
    over = store.run(run)
    assert (over["state"], over["ended_at"], over["rev"]) == ("done", T0 + 2, 2)
    assert store.open_runs() == [] and store.claim_ready(run) is None
    again = store.start_run({"action": "run", "id": over["playbook"], "if_rev": 1}, [])
    assert not again.replayed and again.run["seq"] == over["seq"] + 1


def test_past_runs_page_without_a_gap(rack):
    store = rack.store()
    playbook = saved(store, body_of(you("S1")))
    for _ in range(7):
        run = store.start_run({"action": "run", "id": playbook, "if_rev": 1}, []).run["id"]
        store.settle(press("done", run, "S1", 1))
    seen, read = [], {"runs": playbook, "limit": 3}
    while True:
        page = store.past_runs(read)
        seen += [row["seq"] for row in page["runs"]]
        if page["next_before"] is None:
            break
        read["before"] = page["next_before"]
    assert seen == [7, 6, 5, 4, 3, 2, 1]


def test_a_page_of_past_runs_costs_the_same_however_many_there_are(rack):
    """Counted in the steps SQLite takes, so no clock is asked. A page that read every run would take ten times as many."""
    store = rack.store()
    playbook, other = (saved(store, body_of(you("S1"))) for _ in range(2))

    def runs(count: int) -> None:
        """Runs that are over, one of the other playbook after each: written in one transaction, as RUN and STOP leave them."""
        with store.db.write() as conn:
            for _ in range(count):
                for of in (playbook, other):
                    seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM playbook_runs").fetchone()[0]
                    conn.execute(
                        "INSERT INTO playbook_runs (seq, id, playbook, playbook_rev, state, started_at, bytes, body)"
                        " SELECT ?, ?, p.seq, p.rev, 'open', ?, v.bytes, v.body"
                        " FROM playbooks p JOIN playbook_revisions v ON v.playbook = p.seq AND v.rev = p.rev WHERE p.id = ?",
                        (seq, f"RUN-{seq:08x}", T0, of),
                    )
                    conn.execute("INSERT INTO playbook_run_steps (run, ord, step, state) VALUES (?, 0, 'S1', 'ready')", (seq,))
                    conn.execute("UPDATE playbook_runs SET state = 'stopped', ended_at = ? WHERE seq = ?", (T0 + 1, seq))

    def page(**read) -> tuple[dict, int]:
        taken = []

        class Counted(RackDb):
            def _open(self) -> sqlite3.Connection:
                conn = super()._open()
                conn.set_progress_handler(lambda: taken.append(1) and None, 1)
                return conn

        counted = replace(store, db=Counted(store.db.path))
        return counted.past_runs({"runs": playbook, "limit": 20, **read}), len(taken)

    runs(21)
    few, cost = page()
    runs(179)
    many, cost_of_many = page()
    deep, cost_of_deep = page(before=many["next_before"])
    assert [len(one["runs"]) for one in (few, many, deep)] == [20] * 3
    assert cost > 0 and max(cost_of_many, cost_of_deep) < cost * 1.2
    seen, before = [], None
    while before is not None or not seen:
        read, _ = page(limit=50, **({"before": before} if before else {}))
        seen += [row["id"] for row in read["runs"]]
        before = read["next_before"]
    assert len(seen) == len(set(seen)) == 200


# ── Versions, and undo ────────────────────────────────────────────────────────────────────────────────────────────


def history(rack: Rack) -> list[tuple]:
    with RackDb(rack.path).read() as conn:
        return [tuple(row) for row in conn.execute("SELECT * FROM playbook_revisions ORDER BY playbook, rev")]


def test_an_undo_is_undone_and_rewrites_nothing(rack):
    store = rack.store()
    first, second = body_of(you("S1"), you("S2")), body_of(you("S1"), agent("S3", rack.directory("a")), title="Other")
    playbook = saved(store, first)
    rack.clock.now += wire.PLAYBOOK_FOLD_SECONDS
    save(store, playbook, 1, second)
    before = history(rack)
    back = store.undo(undo(playbook, 2, 1))
    assert (back["rev"], back["body"]) == (3, first)
    again = store.undo(undo(playbook, 3, 2))  # at once: an undo is never taken for a quick edit
    assert (again["rev"], again["body"]) == (4, second)
    assert history(rack)[:2] == before
    versions = store.detail({"id": playbook})["versions"]
    assert [(one["rev"], one["by"], one["back_to"], one["previous"]) for one in versions] == [
        (4, "operator", 2, 3),
        (3, "operator", 1, 2),
        (2, "operator", None, 1),
        (1, "operator", None, None),
    ]
    assert versions[0]["changes"] == versions[2]["changes"]
    assert [(one["step"], one["change"]) for one in versions[1]["changes"]["steps"]] == [("S2", "added"), ("S3", "removed")]


def test_an_undo_at_a_stale_rev_stores_nothing_and_says_what_is_there(rack):
    store = rack.store()
    playbook = saved(store, body_of(you("S1")))
    for rev in (1, 2):
        rack.clock.now += wire.PLAYBOOK_FOLD_SECONDS
        save(store, playbook, rev, body_of(you("S1"), title=f"Edit {rev}"))
    before = rack.rows()
    refused = refusal(store.undo, undo(playbook, 2, 1))
    assert (refused.code, refused.status, refused.more["playbook"]["rev"]) == ("stale_rev", 409, 3)
    assert refused.more["playbook"]["body"]["title"] == "Edit 2" and rack.rows() == before


def test_quick_edits_are_one_version_and_leave_an_undo_alone(rack):
    store = rack.store()
    playbook = saved(store, body_of(you("S1")))
    rack.clock.now += wire.PLAYBOOK_FOLD_SECONDS
    save(store, playbook, 1, body_of(you("S1"), title="More"))
    store.undo(undo(playbook, 2, 1))
    for rev in range(3, 8):
        rack.clock.now += wire.PLAYBOOK_FOLD_SECONDS - 1
        save(store, playbook, rev, body_of(you("S1"), title=f"Edit {rev}"))
    assert [one["rev"] for one in store.detail({"id": playbook})["versions"]] == [8, 3, 2, 1]


def test_versions_page_without_a_gap(rack, monkeypatch):
    monkeypatch.setattr(playbook_store, "PLAYBOOK_VERSIONS_PAGE", 2)
    store = rack.store()
    playbook = saved(store, body_of(you("S1")))
    for rev in range(1, 5):
        rack.clock.now += wire.PLAYBOOK_FOLD_SECONDS
        save(store, playbook, rev, body_of(you("S1"), title=f"Edit {rev}"))
    pages = [store.detail({"id": playbook, **({"before": before} if before else {})}) for before in (None, 4, 2)]
    assert [[one["rev"] for one in page["versions"]] for page in pages] == [[5, 4], [3, 2], [1]]
    assert [page["next_before"] for page in pages] == [4, 2, None]


def test_ids_are_given_once(rack):
    given = iter(["P-00000001", "P-00000001", "P-00000002"])
    store = PlaybookStore(RackDb(rack.path), clock=rack.clock, new_id=lambda prefix: next(given))
    assert [saved(store, body_of(you("S1"))) for _ in range(2)] == ["P-00000001", "P-00000002"]
    own = PlaybookStore(RackDb(rack.path))
    playbook = saved(own, body_of(agent("S1", rack.directory("a"))))
    run = own.start_run({"action": "run", "id": playbook, "if_rev": 1}, [rack.directory("a")]).run["id"]
    assert wire.PLAYBOOK_ID_RE.fullmatch(playbook) and wire.PLAYBOOK_RUN_RE.fullmatch(run)
    assert len(own.claim_ready(run).lineage) == 36


# ── Room ──────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_full_store_refuses_what_adds_to_it_and_ends_what_runs(rack, monkeypatch):
    store = rack.store()
    run = started(store, body_of(agent("S1", rack.directory("a"))))
    lineage = at_work(store, run).lineage
    playbook = store.run(run)["playbook"]
    with RackDb(rack.path).read() as conn:
        held = conn.execute(f"SELECT {playbook_store._HELD}").fetchone()[0]
    monkeypatch.setattr(playbook_store, "PLAYBOOK_STORE_MAX_BYTES", held)
    before = rack.rows()
    for call in (
        lambda: saved(store, body_of(you("S1"))),
        lambda: save(store, playbook, 1, body_of(you("S1"), title="More")),
        lambda: store.verb(lineage, {"verb": "sub", "text": "One part"}),
        lambda: store.verb(lineage, {"verb": "caveat", "text": "It drips", "again": False}),
    ):
        refused = refusal(call)
        assert refused.code == "full" and str(held) in refused.message
    assert rack.rows() == before
    longest = "\U0001f372" * wire.PLAYBOOK_LINE_MAX
    assert store.verb(lineage, {"verb": "done", "text": longest})["result"] == longest
    assert store.run(run)["state"] == "done"


@pytest.mark.parametrize(
    "cap, call",
    [
        ("PLAYBOOKS_MAX", lambda store, playbook: saved(store, body_of(you("S1")))),
        ("PLAYBOOK_RUNS_MAX", lambda store, playbook: store.start_run({"action": "run", "id": playbook, "if_rev": 1}, [])),
    ],
)
def test_past_a_cap_is_a_refusal_that_names_it(rack, monkeypatch, cap, call):
    store = rack.store()
    playbook = saved(store, body_of(you("S1")))
    run = store.start_run({"action": "run", "id": playbook, "if_rev": 1}, []).run["id"]
    store.settle(press("done", run, "S1", 1))
    monkeypatch.setattr(playbook_store, cap, 1)
    before = rack.rows()
    refused = refusal(call, store, playbook)
    assert refused.code == "full" and "holds 1 " in refused.message
    assert rack.rows() == before


def test_a_playbook_with_all_its_versions_refuses_while_another_still_saves(rack, monkeypatch):
    monkeypatch.setattr(playbook_store, "PLAYBOOK_VERSIONS_MAX", 2)
    store = rack.store()
    full, other = saved(store, body_of(you("S1"))), saved(store, body_of(you("S1")))
    rack.clock.now += wire.PLAYBOOK_FOLD_SECONDS
    assert save(store, full, 1, body_of(you("S1"), title="More"))["rev"] == 2
    rack.clock.now += wire.PLAYBOOK_FOLD_SECONDS
    before = rack.rows()
    for call in (
        lambda: save(store, full, 2, body_of(you("S1"), title="Yet more")),
        lambda: store.undo({"action": "undo", "id": full, "if_rev": 2, "to": 1}),
    ):
        refused = refusal(call)
        assert refused.code == "full" and "this playbook has 2 versions, the most it may" in refused.message
    assert rack.rows() == before
    assert save(store, other, 1, body_of(you("S1"), title="More"))["rev"] == 2
    assert saved(store, body_of(you("S1"))) not in (full, other)


def test_an_edit_that_folds_needs_no_room_for_a_version(rack, monkeypatch):
    store = rack.store()
    playbook = saved(store, body_of(you("S1")))
    monkeypatch.setattr(playbook_store, "PLAYBOOK_VERSIONS_MAX", 1)
    assert save(store, playbook, 1, body_of(you("S1"), title="More"))["rev"] == 2
    rack.clock.now += wire.PLAYBOOK_FOLD_SECONDS
    assert refusal(save, store, playbook, 2, body_of(you("S1"), title="Later")).code == "full"


# ── What nothing can do, whatever the code above the file does ────────────────────────────────────────────────────


@pytest.fixture
def lived(rack):
    """A rack with a run that is over (RUN-00000001) and an open one, each in the second round of a loop, with a sub-step and a
    caveat in both rounds."""
    store = rack.store()
    for _ in range(2):
        loop = {"from": "S1", "rounds": 3}
        body = body_of(agent("S1", rack.directory("a"), again=loop), agent("S2", rack.directory("b"), "S1"))
        run = started(store, body)
        lineage = at_work(store, run).lineage
        store.verb(lineage, {"verb": "sub", "text": "An old part"})
        store.verb(lineage, {"verb": "caveat", "text": "It creaks", "again": True})
        store.verb(lineage, {"verb": "done", "text": "Not yet.", "again": True})
        lineage = at_work(store, run).lineage
        store.verb(lineage, {"verb": "sub", "text": "One part"})
        store.verb(lineage, {"verb": "caveat", "text": "It drips", "again": False})
        if run == "RUN-00000001":
            store.stop({"action": "stop", "run": run, "if_rev": 1})
    return rack


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE playbook_revisions SET body = '{}'",
        "UPDATE playbook_revisions SET at = 1",
        "DELETE FROM playbooks",
        "UPDATE playbooks SET id = 'P-0000dead' WHERE seq = 1",
        "DELETE FROM playbook_runs",
        "UPDATE playbook_runs SET body = '{}' WHERE state = 'open'",
        "UPDATE playbook_runs SET state = 'open', ended_at = NULL WHERE seq = 1",
        "UPDATE playbook_runs SET ended_at = 1 WHERE seq = 1",
        "DELETE FROM playbook_run_steps",
        "UPDATE playbook_run_steps SET state = 'done', rev = 4, holds = NULL, settled_by = 'operator', ended_at = 1 WHERE run = 1",
        "UPDATE playbook_run_steps SET note = 'Other' WHERE run = 2",
        "UPDATE playbook_run_steps SET rev = 9 WHERE run = 2",
        "UPDATE playbook_run_steps SET attempt = 9 WHERE run = 2",
        "INSERT INTO playbook_run_steps (run, ord, step, state) VALUES (1, 9, 'S9', 'waiting')",
        "DELETE FROM playbook_sub_steps",
        "UPDATE playbook_sub_steps SET state = 'done' WHERE run = 1",
        "UPDATE playbook_sub_steps SET text = 'Other' WHERE run = 2",
        "INSERT INTO playbook_sub_steps VALUES (1, 0, 9, 'todo', 1, 'x')",
        "DELETE FROM playbook_caveats",
        "UPDATE playbook_caveats SET again = 1 WHERE run = 1",
        "UPDATE playbook_caveats SET text = 'Other' WHERE run = 2",
        "INSERT INTO playbook_caveats VALUES (1, 0, 9, 0, 1, 'x')",
        "DELETE FROM playbook_rounds",
        "UPDATE playbook_rounds SET result = 'Other'",
        "UPDATE playbook_run_steps SET spent = 1 WHERE run = 2",
        # No line goes, and no step waits again, before its round is kept.
        "DELETE FROM playbook_sub_steps WHERE run = 2",
        "DELETE FROM playbook_caveats WHERE run = 2",
        "UPDATE playbook_run_steps SET state = 'waiting', rev = rev + 1, lineage = NULL, started_at = NULL WHERE run = 2 AND ord = 0",
        # A round of a step that is not settled, one of a run that is over, and one that skips a number.
        *(
            "INSERT INTO playbook_rounds SELECT s.run, s.ord, {n}, s.rev, 'done', s.attempt, s.lineage, s.started_at, 1, 'x',"
            f" NULL, 0, '[]', '[]' FROM playbook_run_steps s WHERE s.run = {run} AND s.ord = 0".format(n=n)
            for run, n in ((2, 2), (1, 2), (2, 4))
        ),
    ],
)
def test_the_file_itself_refuses_to_rewrite_history(lived, sql):
    before = lived.rows()
    with pytest.raises(sqlite3.IntegrityError), RackDb(lived.path).write() as conn:
        conn.execute(sql)
    assert lived.rows() == before


def whole_playbook(rack: Rack, *, loop: bool = True) -> tuple[PlaybookStore, str]:
    """A playbook with a row in every table: two versions, a run that is over with its lines and, with a `loop`, an earlier round,
    and a draft of a change."""
    store = rack.store()
    more = {"again": {"from": "S1", "rounds": 2}} if loop else {}
    run = started(store, body_of(agent("S1", rack.directory("a"), **more)))
    if loop:
        store.verb(at_work(store, run).lineage, {"verb": "done", "text": "Not yet.", "again": True})
    lineage = at_work(store, run).lineage
    store.verb(lineage, {"verb": "sub", "text": "One part"})
    store.verb(lineage, {"verb": "caveat", "text": "It drips", "again": True})
    store.verb(lineage, {"verb": "done", "text": "Tidied."})
    playbook = store.run(run)["playbook"]
    lines = [{"step": "S1", "kind": "caveat", "text": "It drips"}]
    store.keep(wire.check_action({"action": "keep", "run": run, "if_rev": 1, "items": lines}))
    author = {"lineage": "b0b0b0b0-0000-4000-8000-000000000001", "name": "vc-9"}
    said = {"id": playbook, "if_rev": 2, "body": body_of(you("S1"), title="Other")}
    store.propose(wire.check_propose(said), author, [])
    return store, playbook


def test_a_delete_takes_every_row_of_one_playbook_and_none_of_another(rack):
    store = rack.store()
    other = started(store, body_of(agent("S1", rack.directory("b"))))
    store.verb(at_work(store, other).lineage, {"verb": "caveat", "text": "It creaks", "again": False})
    before = rack.rows()
    store, playbook = whole_playbook(rack)
    with RackDb(rack.path).read() as conn:
        assert all(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in TABLES)
    store.delete({"action": "delete", "id": playbook, "if_rev": 2}, ())
    assert rack.rows() == before
    assert store.start_run({"action": "run", "id": saved(store, body_of(you("S1"))), "if_rev": 1}, []).run["state"] == "open"


def test_a_delete_makes_room_when_the_store_is_full(rack, monkeypatch):
    store = rack.store()
    monkeypatch.setattr(playbook_store, "PLAYBOOKS_MAX", 1)
    playbook = saved(store, body_of(you("S1")))
    store.archive({"action": "archive", "id": playbook, "if_rev": 1})
    assert refusal(saved, store, body_of(you("S1"))).code == "full"
    store.delete({"action": "delete", "id": playbook, "if_rev": 1}, ())
    assert saved(store, body_of(you("S1")))


def test_a_run_that_was_read_before_its_playbook_was_deleted_offers_nothing(rack):
    store, playbook = whole_playbook(rack)
    run = store.run("RUN-00000001")
    store.delete({"action": "delete", "id": playbook, "if_rev": 2}, ())
    assert store.learned(run) == []


@pytest.mark.parametrize("table", TABLES[1:])
def test_the_file_refuses_a_delete_that_leaves_a_part_behind(rack, table):
    """Whatever the code does: a trigger refuses the next row, or the foreign keys refuse the commit."""
    _, playbook = whole_playbook(rack)
    before = rack.rows()
    with pytest.raises(sqlite3.IntegrityError), RackDb(rack.path).write() as conn:
        conn.execute("PRAGMA defer_foreign_keys = ON")
        conn.execute("DELETE FROM playbooks WHERE id = ?", (playbook,))
        for part in TABLES[1:]:
            if part != table:
                conn.execute(f"DELETE FROM {part}")
    assert rack.rows() == before


@pytest.mark.parametrize("table", TABLES[:-1])  # a draft has a DISCARD of its own
def test_no_part_of_a_playbook_that_stays_can_be_deleted_with_the_keys_asked_later(lived, table):
    """`lived` has an open run of one playbook and a run that is over of another."""
    before = lived.rows()
    with pytest.raises(sqlite3.IntegrityError), RackDb(lived.path).write() as conn:
        conn.execute("PRAGMA defer_foreign_keys = ON")
        conn.execute(f"DELETE FROM {table}")
    assert lived.rows() == before


def test_a_rack_from_before_the_delete_keeps_its_playbooks_and_can_delete_them(rack, monkeypatch):
    with monkeypatch.context() as older:
        older.setattr(rack_db, "SCHEMA_VERSION", 28)
        # What a step says since V33 and V35. The rest of the store reads and writes that file as it was.
        steps_then = "SELECT *, 0 AS added, NULL AS saved_as, NULL AS delivery FROM playbook_run_steps WHERE run = ? ORDER BY ord"
        older.setattr(playbook_store, "_steps", lambda conn, run: conn.execute(steps_then, (run["seq"],)).fetchall())
        rounds = " + (SELECT COALESCE(SUM(bytes), 0) FROM playbook_rounds)"  # since V38
        assert rounds in playbook_store._HELD
        older.setattr(playbook_store, "_HELD", playbook_store._HELD.replace(rounds, ""))
        older.setitem(globals(), "TABLES", tuple(table for table in TABLES if table != "playbook_rounds"))
        _, playbook = whole_playbook(rack, loop=False)
        before = rack.rows()
        with pytest.raises(sqlite3.IntegrityError, match="never removed"), RackDb(rack.path).write() as conn:
            conn.execute("DELETE FROM playbooks")
    store = rack.store()
    assert store.detail({"id": playbook})["playbook"]["rev"] == 2 and len(rack.rows()) == len(before)
    store.delete({"action": "delete", "id": playbook, "if_rev": 2}, ())
    assert rack.rows() == []


def joinable(rack) -> tuple[PlaybookStore, dict]:
    """An open run whose last step waits, and the join of a draft that puts a step before it."""
    store = rack.store()
    first, last = agent("S1", rack.directory("a")), agent("S2", rack.directory("b"), after=["S1"])
    run = started(store, body_of(first, last))
    body = wire.check_body(body_of(first, {**last, "after": ["S1", "S3"]}, agent("S3", rack.directory("c"), after=["S1"])))
    playbook = store.run(run)["playbook"]
    draft = store.propose({"id": playbook, "if_rev": 1, "body": body}, {"lineage": "l", "name": "vc-1"}, directories(body))
    return store, {"action": "join", "draft": draft, "run": run, "if_rev": 1, "waits": ["S2"], "save": False}


def test_a_join_pressed_twice_adds_its_steps_once(rack):
    store, join = joinable(rack)
    saved = [rack.directory("c")]
    run = store.join(join, saved)
    assert run["added"] == [{"step": "S3", "saved_as": None}] and [step["step"] for step in run["steps"]] == ["S1", "S2", "S3"]
    assert refusal(store.join, join, saved).code == "unknown_draft"
    assert store.run(join["run"]) == run


@pytest.mark.parametrize("action", ["done", "skip"])
def test_saving_a_later_join_leaves_a_settled_run_only_step_alone(rack, action):
    store = rack.store()
    run = started(store, body_of(you("S1")))
    book = store.run(run)["playbook"]

    def join(body, save):
        draft = store.propose({"id": book, "if_rev": 1, "body": body}, {"lineage": "l", "name": "vc-1"}, [])
        return store.join({"action": "join", "draft": draft, "run": run, "if_rev": 1, "waits": [], "save": save}, [])

    join(body_of(you("S1"), you("S2")), False)
    store.settle(press(action, run, "S2", 1))
    settled = store.run(run)["steps"][1]
    body = body_of(you("S1"), you("S2"), you("S3", "S2"))
    result = join(body, True)
    assert result["steps"][1] == settled
    assert result["steps"][2]["state"] == "ready"
    assert result["added"] == [{"step": "S2", "saved_as": None}, {"step": "S3", "saved_as": "S3"}]
    assert store.detail({"id": book})["playbook"]["body"] == body


def test_a_step_that_joined_keeps_the_step_of_the_playbook_it_is(rack):
    store, join = joinable(rack)
    assert store.join({**join, "save": True}, [rack.directory("c")])["added"] == [{"step": "S3", "saved_as": "S3"}]
    for changed in ("saved_as = 'S2'", "saved_as = NULL"):
        with pytest.raises(sqlite3.IntegrityError), RackDb(rack.path).write() as conn:
            conn.execute(f"UPDATE playbook_run_steps SET {changed} WHERE step = 'S3'")


def test_a_join_that_is_refused_leaves_the_run_and_the_draft(rack, monkeypatch):
    store, join = joinable(rack)
    before = rack.rows()
    assert refusal(store.join, join, []).code == "unknown_directory"
    with monkeypatch.context() as small:
        small.setattr(playbook_store, "PLAYBOOK_STORE_MAX_BYTES", 1)
        assert refusal(store.join, join, [rack.directory("c")]).code == "full"
    # The step that was to wait has begun since the operator looked.
    store.settle({"action": "skip", "run": join["run"], "step": "S1", "if_rev": 1})
    moved = rack.rows()
    assert refusal(store.join, join, [rack.directory("c")]).code == "bad_state"
    assert rack.rows() == moved != before


def test_a_step_that_joined_is_claimed_like_any_other(rack):
    store, join = joinable(rack)
    store.join(join, [rack.directory("c")])
    store.settle({"action": "skip", "run": join["run"], "step": "S1", "if_rev": 1})
    claimed = store.claim_ready(join["run"])
    assert (claimed.step, claimed.directory) == ("S3", os.path.realpath(rack.directory("c")))


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE playbook_runs SET body = '{}', bytes = bytes + 1",
        "UPDATE playbook_runs SET body = body || ' ', bytes = bytes",
        "UPDATE playbook_runs SET note = 'other'",
        "UPDATE playbook_run_steps SET added = 1 - added",
        "UPDATE playbook_run_steps SET saved_as = step",
    ],
)
def test_the_file_only_lets_an_open_run_grow(rack, sql):
    joinable(rack)
    with pytest.raises(sqlite3.IntegrityError), RackDb(rack.path).write() as conn:
        conn.execute(sql)


def test_a_version_gives_way_only_as_the_newest_plain_save_no_run_has_used(rack):
    store = rack.store()

    def remove(playbook: str, rev: int) -> None:
        with RackDb(rack.path).write() as conn:
            seq = conn.execute("SELECT seq FROM playbooks WHERE id = ?", (playbook,)).fetchone()[0]
            conn.execute("DELETE FROM playbook_revisions WHERE playbook = ? AND rev = ?", (seq, rev))

    playbook = saved(store, body_of(you("S1")))
    with pytest.raises(sqlite3.IntegrityError):
        remove(playbook, 1)  # the newest plain save, with nothing in its place: the playbook would have no body
    rack.clock.now += wire.PLAYBOOK_FOLD_SECONDS
    save(store, playbook, 1, body_of(you("S1"), title="More"))
    store.undo({"action": "undo", "id": playbook, "if_rev": 2, "to": 1})
    for rev in (1, 2, 3):
        with pytest.raises(sqlite3.IntegrityError, match="gives way"):
            remove(playbook, rev)
    ran = store.run(started(store, body_of(you("S1"))))["playbook"]
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        remove(ran, 1)


def test_the_file_moves_a_step_exactly_as_the_wire_says(rack):
    """`playbook_run_steps_move` against PLAYBOOK_STEP_CHANGES, every pair of states."""
    allowed = {(was, to) for change in wire.PLAYBOOK_STEP_CHANGES.values() for was, to in change.items()}
    more = {
        "starting": "lineage = 'x', started_at = 1, attempt = attempt + (state = 'ready')",
        "running": "lineage = 'x', started_at = 1",
        "done": "ended_at = 1, settled_by = 'operator'",
        "skipped": "ended_at = 1, settled_by = 'operator'",
    }
    body = body_of(you("S1"))
    playbook = saved(rack.store(), body)
    rack.store().start_run({"action": "run", "id": playbook, "if_rev": 1}, [])
    moved = set()
    for was in wire.PLAYBOOK_STEP_STATES:
        for to in wire.PLAYBOOK_STEP_STATES:
            if was == to:
                continue
            with RackDb(rack.path).read() as conn:
                conn.execute("BEGIN IMMEDIATE")
                at_work = was in ("starting", "running")
                settled = was in wire.PLAYBOOK_SETTLED
                conn.execute(
                    "INSERT INTO playbook_run_steps (run, ord, step, state, attempt, lineage, started_at, ended_at, settled_by)"
                    " VALUES (1, 1, 'S2', ?, ?, ?, ?, ?, ?)",
                    (
                        was,
                        int(at_work),
                        *(("x", 1) if at_work else (None, None)),
                        *((1, "operator") if settled else (None, None)),
                    ),
                )
                if settled:
                    conn.execute(
                        "INSERT INTO playbook_rounds (run, ord, round, rev, state, attempt, ended_at, bytes, sub_steps, caveats)"
                        " VALUES (1, 1, 1, 1, ?, 0, 1, 0, '[]', '[]')",
                        (was,),
                    )
                nothing = "lineage = NULL, started_at = NULL" + (", ended_at = NULL, settled_by = NULL" if settled else "")
                columns = more.get(to, nothing)
                try:
                    conn.execute(f"UPDATE playbook_run_steps SET state = ?, rev = 2, {columns} WHERE ord = 1", (to,))
                    moved.add((was, to))
                except sqlite3.IntegrityError as error:
                    assert "does not move so" in str(error) or "never changes" in str(error), (was, to, str(error))
                finally:
                    conn.execute("ROLLBACK")
    assert moved == allowed


def test_the_file_guards_exclusive_runs_and_directories_across_playbooks(rack):
    store = rack.store()
    body = body_of(agent("S1", rack.directory("a")))
    first = started(store, body)
    started(store, {**body, "parallel": True})
    held = store.claim_ready(first).directory
    with pytest.raises(sqlite3.IntegrityError, match="open run"), RackDb(rack.path).write() as conn:
        conn.execute(
            "INSERT INTO playbook_runs (id, playbook, playbook_rev, state, started_at, bytes, body, request_id) "
            "SELECT 'RUN-00000003', playbook, playbook_rev, state, started_at, bytes, body, 'another' FROM playbook_runs WHERE seq = 1"
        )
    with pytest.raises(sqlite3.IntegrityError, match="holds"), RackDb(rack.path).write() as conn:
        conn.execute(
            "UPDATE playbook_run_steps SET state = 'starting', rev = 2, attempt = 1, lineage = 'x', started_at = 1, holds = ? "
            "WHERE run = 2",
            (held,),
        )


def test_the_file_keeps_two_steps_out_of_one_directory(rack):
    store = rack.store()
    run = started(store, body_of(agent("S1", rack.directory("a")), agent("S2", rack.directory("b"))))
    held = store.claim_ready(run).directory
    claim = "UPDATE playbook_run_steps SET state = 'starting', rev = 2, attempt = 1, lineage = 'x', started_at = 1, holds = ?"
    with pytest.raises(sqlite3.IntegrityError, match="holds"), RackDb(rack.path).write() as conn:
        conn.execute(f"{claim} WHERE step = 'S2'", (held,))


# ── Refusals ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_refusal_has_a_code_of_the_wire_and_never_quotes_what_it_refused(rack):
    with pytest.raises(ValueError):
        PlaybookRefused("nope", "x")
    store = rack.store()
    playbook = saved(store, body_of(you("S1")))
    note = {"step": "S9", "text": "sentinel"}
    refused = refusal(store.start_run, {"action": "run", "id": playbook, "if_rev": 1, "notes": [note]}, [])
    assert refused.code == "unknown_step" and "sentinel" not in json.dumps(refused.reply())


# ── The migration ─────────────────────────────────────────────────────────────────────────────────────────────────


def before_playbooks(path: Path) -> None:
    """A rack.sqlite as the version before the store left it, with a decision in it."""
    (before,) = [n for n, rung in enumerate(rack_db.MIGRATIONS) if "CREATE TABLE playbooks " in rung]
    conn = sqlite3.connect(path, isolation_level=None)
    for step, script in enumerate(rack_db.MIGRATIONS[:before]):
        conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {step + 1};\nCOMMIT;")
    conn.execute(
        "INSERT INTO lead_runs (id, title, lead_identity, parallel_max, spawn_cap, state, created_at)"
        " VALUES ('R0101-ab12', 'written before', 'x', 2, 4, 'open', 0)"
    )
    conn.close()


def test_a_rack_db_from_before_the_store_is_migrated_in_place_and_reopens(rack):
    before_playbooks(rack.path)
    body = body_of(agent("S1", rack.directory("a")))
    run = started(rack.store(), body)
    for _ in range(2):  # opened twice more, each time as a new bridge
        with RackDb(rack.path).read() as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == rack_db.SCHEMA_VERSION
            assert conn.execute("SELECT title FROM lead_runs").fetchone()[0] == "written before"
            assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert rack.store().run(run)["body"] == body
    assert compact_json(rack.store().listing({"show": "live"})["playbooks"][0]["title"]) == '"Tidy"'


def test_two_bridges_open_a_file_from_before_at_once(rack):
    before_playbooks(rack.path)
    gate, listed = threading.Barrier(4), []

    def open_it() -> None:
        store = rack.store()
        gate.wait(10)
        listed.append(store.listing({"show": "live"}))

    threads = [threading.Thread(target=open_it) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert listed == [{"playbooks": [], "archived": 0, "runs": [], "drafts": []}] * 4
