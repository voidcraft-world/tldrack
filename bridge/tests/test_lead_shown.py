"""The `lead` hint: one for each commit that changes what `GET /lead/state` answers, and none for a worker's every hook
(`lead/shown.py`).

`World` (test_lead_state_reuse.py) is one run on a plan with a worker. Its clock stands still unless a test moves it, so two
answers differ only by what was done between them.
"""

from __future__ import annotations

import json
from dataclasses import replace
from http.client import HTTPConnection

import pytest
from lead_fakes import H1, launch_and_start, ok, publish
from test_lead_review_policy import Policy
from test_lead_state_reuse import World
from test_memory_routes import build_rack

from tldrack.decision_secret import SECRET_HEADER
from tldrack.lead.models import LeadModels
from tldrack.lead.shown import SHOWN, triggers
from tldrack.rack_db import RackDb


class Told(World):
    """A world that counts its hints, and holds each to the rule: after the commit, with the change in a read made then."""

    def __init__(self, tmp_path) -> None:
        super().__init__(tmp_path)
        self.hints = 0
        self.service.tick()
        self.last = self.read()
        self.service.runs.db.watch(triggers, self.hint)
        self.service.bridge = replace(self.service.bridge, on_shown=self.hint)

    def hint(self) -> None:
        """What a read begun now says, unless the writer is inside the service's lock: a page's read then waits for it."""
        self.hints += 1
        self.at_hint = None if self.service._lock.locked() else self.read()

    def did(self, act) -> int:
        """Do it. How many hints that was, with the last one's read already showing all of it."""
        self.hints, self.at_hint = 0, self.last
        act()
        now = self.read()
        assert self.at_hint in (None, now), "a change that nobody was told of, or was told of too early"
        assert not self.hints or now != self.last, "a hint for nothing"
        self.last = now
        return self.hints


@pytest.fixture
def told(tmp_path):
    return Told(tmp_path)


# ── every change of a run ────────────────────────────────────────────────────


def test_a_decision_is_told_of_when_it_opens_is_put_off_comes_back_and_ends(told):
    inbox, asked = told.service.inbox, {}
    escalate = lambda title: asked.update(told.verb("escalate", title=title, blocking=True, steps=["S2"]))  # noqa: E731
    assert told.did(lambda: escalate("Which cache?")) >= 1
    assert told.did(lambda: inbox.defer(asked["key"], told.clock.now + 60)) == 1
    told.clock.now += 61
    told.last = told.read()  # the clock alone brings the question back, and the watcher's tick is what says so
    told.hints = 0
    assert [row["key"] for row in inbox.due()] == [asked["key"]] and told.hints == 1
    assert told.did(lambda: inbox.answer(asked["key"], "text", "The small one")) == 1
    assert told.did(lambda: escalate("Which queue?")) >= 1
    assert told.did(lambda: told.verb("escalate", withdraw=asked["key"], reason="settled")) >= 1
    assert told.did(lambda: escalate("Which log?")) >= 1
    assert told.did(lambda: inbox.dismiss(asked["key"], "not now")) == 1


def test_a_step_is_told_of_when_it_is_added_spawned_moved_merged_and_closed(told):
    runs = told.service.runs
    proof = {"pr": 7, "url": "https://github.com/o/r/pull/7", "head": H1, "by": "lead merge"}
    assert told.did(lambda: told.verb("step", steps=[{"id": "S3", "title": "More", "brief": "b"}])) >= 1
    assert told.did(lambda: told.verb("spawn", step="S2")) >= 1
    assert told.did(lambda: runs.update_step(told.run_id, "S1", state="published")) == 1
    assert told.did(lambda: runs.update_step(told.run_id, "S1", merged=proof)) == 1
    assert told.did(lambda: runs.update_step(told.run_id, "S1", state="closed")) == 1


def test_a_run_is_told_of_when_it_starts_is_held_resumed_set_and_ended(told):
    lead = {"lead": told.lead}
    merge = {"auto": "manual", "manual": "auto"}[told.run()["merge"]]
    assert told.did(lambda: told.verb("hold", reason="stop here")) >= 1
    ask = lambda: told.service.runs.ask(told.run_id, "S1", told.worker, "Which one?", blocking=True)  # noqa: E731
    assert told.did(ask) == 1, "a question that waits behind the hold"
    assert told.did(lambda: told.verb("resume", operator_said="go on")) >= 1
    assert told.did(lambda: ok(told.service.handle("merge-mode", {**lead, "merge": merge}, None))) == 1
    for step in ("S1", "S2"):
        told.service.runs.update_step(told.run_id, step, state="abandoned")
    told.last = told.read()
    assert told.did(lambda: told.service.runs.end(told.run_id, "done")) == 1
    assert told.did(lambda: launch_and_start(told.service, told.fake, steps=("S1",))) >= 1


def test_a_wake_is_told_of_when_it_waits_and_when_the_lead_has_heard(told):
    assert told.did(lambda: told.service.runs.event(told.run_id, "ready", "S1", {})) == 1
    assert told.did(lambda: told.verb("status")) >= 1


def test_the_operators_model_pair_and_a_stall_are_told_of_with_no_write_to_the_store(told, tmp_path):
    told.service.models = LeadModels(tmp_path / "models.json")
    told.last = told.read()
    assert told.did(lambda: ok(told.service.handle("models", {"worker_model": "sonnet"}, None))) == 1
    told.fake.row(told.lead, told.service.runs.run(told.run_id)["lead_identity"], state="free")
    told.fake.panes[told.lead] = "no input box here"
    told.service.runs.event(told.run_id, "ready", "S1", {})
    for _ in range(80):
        told.hints = 0
        told.clock.now += 5
        told.service.tick()
        if told.run()["stalled"]:
            break
    assert told.run()["stalled"] and told.hints >= 1


def test_a_review_that_ends_and_the_one_that_replaces_it_are_told_of(tmp_path):
    policy, seen = Policy(tmp_path), []
    try:
        lead, run_id = policy.run()
        policy.worker(lead, run_id)
        publish(policy.fake, policy.service.runs.step(run_id, "S1")["branch"])
        newest = lambda: (policy.view(run_id)["summaries"] or [{}])[0]  # noqa: E731
        policy.service.runs.db.watch(triggers, lambda: seen.append((newest().get("revision"), newest().get("state"))))
        for head in (H1, "d" * 40):
            policy.review(run_id, "step:1.2", head)
            assert seen[0] == (head, "pending") and seen[-1] == (head, "finished")
            seen.clear()
    finally:
        policy.reviewer.stop()


# ── what is no change ────────────────────────────────────────────────────────


def test_a_workers_turns_are_no_change_however_many(told):
    """The watcher stores what it saw of each worker (`observed`) at every tick. Nothing of it is in the answer."""
    row, stored = next(row for row in told.fake.rows if row["session"] == told.worker), set()

    def hooks() -> None:
        for turn in range(100):
            row.update(state=("busy", "free", "attention")[turn % 3], prompted=True)
            told.service.note_live(told.fake.rows)
            told.service.tick()
            stored.add(json.dumps(told.service.runs.step(told.run_id, "S1")["observed"], sort_keys=True))

    assert told.did(hooks) == 0
    assert len(stored) >= 3, "the ticks did write"


def test_the_same_value_again_a_refusal_and_another_store_are_no_change(told):
    runs, db = told.service.runs, told.service.runs.db
    state = runs.step(told.run_id, "S1")["state"]
    assert told.did(lambda: runs.update_step(told.run_id, "S1", state=state)) == 0
    assert told.did(lambda: told.service.inbox.ask(source="other", title="Not a run's", detail="", blocking=True)) == 0

    def fails() -> None:
        with pytest.raises(RuntimeError), db.write() as conn:
            conn.execute("UPDATE lead_steps SET state = 'closed'")
            raise RuntimeError("no")

    assert told.did(fails) == 0
    assert told.did(lambda: runs.update_step(told.run_id, "S1", observed={"a": 1})) == 0, "and what it left is not the next one's"


def test_a_session_that_goes_comes_back_or_is_another_agent_is_told_of_once(told):
    note = lambda: told.service.note_live(told.fake.rows)  # noqa: E731
    assert told.did(note) == 0, "the first look is no news"
    row = next(row for row in told.fake.rows if row["session"] == told.worker)
    assert told.did(lambda: (told.fake.drop(told.worker), note(), note())) == 1
    assert told.did(lambda: (told.fake.rows.append(row), note())) == 1
    assert told.did(lambda: (told.fake.row(told.worker, "another"), note())) == 1
    told.hints = 0
    told.fake.drop(told.lead)
    note()
    assert told.hints == 1 and not told.run()["lead_live"]


def test_every_column_that_is_named_is_one_and_the_file_keeps_none_of_it(tmp_path):
    db = RackDb(tmp_path / "rack.sqlite")
    db.watch(triggers, lambda: None)
    with db.write() as conn:
        made = [row[0] for row in conn.execute("SELECT name FROM temp.sqlite_master WHERE type = 'trigger'")]
        assert len(made) == 2 * len(SHOWN)
        assert conn.execute("SELECT 1 FROM main.sqlite_master WHERE name LIKE 'lead_shown_%'").fetchone() is None
        for table, (columns, _when) in SHOWN.items():
            assert set(columns) <= {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}, table


# ── over HTTP ────────────────────────────────────────────────────────────────


def test_a_press_is_on_the_stream_before_it_is_answered_and_lead_is_never_advertised(tmp_path, monkeypatch):
    rack, httpd = build_rack(tmp_path, monkeypatch)
    stream = HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=5)
    try:
        inbox, db = rack.handler.lead.inbox, rack.handler.lead.runs.db
        stream.request("GET", "/events")
        frames = stream.getresponse()

        def hinted() -> int:
            while frames.readline() != b"event: changed\n":
                pass
            hint = json.loads(frames.readline().removeprefix(b"data: "))
            assert hint["domain"] == "lead"
            return hint["rev"]

        def decisions() -> list[str]:
            (run,) = json.loads(rack.call("GET", "/lead/state")[1])["runs"]
            return [row["key"] for row in run["decisions"]]

        with db.write() as conn:
            conn.execute(
                "INSERT INTO lead_runs (id, title, lead_identity, parallel_max, spawn_cap, state, created_at)"
                " VALUES ('R0001-abcd', 'Load', 'x', 2, 4, 'open', 0)"
            )
        assert hinted() == 1
        key = inbox.ask(source="lead", run_id="R0001-abcd", title="Which?", detail="", blocking=True)["key"]
        assert hinted() == 2 and decisions() == [key]
        press = {SECRET_HEADER: "s" * 43, "Origin": "http://127.0.0.1:7791"}
        response, body = rack.call("POST", "/inbox/answer", {"key": key, "kind": "text", "answer": "This"}, headers=press)
        assert response.status == 200, body
        assert hinted() == 3 and decisions() == []
        assert "lead" not in json.loads(rack.call("GET", "/snapshot")[1])["changes"]["revs"]
    finally:
        stream.close()
        httpd.shutdown()
        httpd.server_close()
