"""The store of fix jobs (fixes/store.py): the wire's exchange replayed step for step, one job per subject and one session per
job whoever asks at once, refusals that store nothing, a history that nothing can edit, and a rack.sqlite from before the
store that migrates in place."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Mapping
from itertools import count
from pathlib import Path
from urllib.parse import parse_qsl

import pytest
import test_findings
import test_lesson_store
from test_findings import agent, report
from test_shared_memory import Clock, HeldDb

from tldrack import findings, rack_db
from tldrack.findings import (
    FINDING_CLAIMS_MAX,
    FindingDecision,
    FindingFixClaim,
    FindingLink,
    FindingMember,
    FindingRefused,
    FindingStore,
)
from tldrack.fixes import wire
from tldrack.fixes.engine import FixEngine, Rack, wire_job
from tldrack.fixes.finishes import FixFinishes
from tldrack.fixes.store import Asked, FixRefused, FixStore, StoredJob
from tldrack.rack_db import RackDb
from tldrack.session_engine import LiveSession

EXCHANGE = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/fixes-exchange.json").read_text(encoding="utf-8")
)
BOX = "recipe-box-0123abcd"
PULL = "https://github.com/sample-org/recipe-box/pull/12"
#: The commit that every `ready` of a replay stands for.
HEAD = "a" * 40


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "rack.sqlite"


def lineage_of(n: int) -> str:
    return f"{n:08x}-0000-4000-8000-000000000000"


def store_at(path: Path, db: RackDb | None = None, prefix: str = "0") -> FixStore:
    """A store on its own RackDb: its own lock and its own connections, as another process has."""
    ids, lineages = count(1), count(int(prefix) * 1000 + 1)
    return FixStore(
        db or RackDb(path),
        lambda job: f"wt-{job.lower()}",
        clock=Clock(),
        new_id=lambda: f"FIX-{prefix}{next(ids):07d}",
        new_lineage=lambda: lineage_of(next(lineages)),
    )


def problems(path: Path, how_many: int = 1) -> list[str]:
    """New findings, each a problem of its own."""
    store, a = FindingStore(RackDb(path), clock=Clock()), agent(lineage_of(0xA), "rs-dev-a")
    return [
        store.capture(report(f"sub-problem-{n:03d}", description=f"Page {n} of the book is blank"), a).id for n in range(how_many)
    ]


def queued(store: FixStore, path: Path, how_many: int = 1, press: str = "press-000001") -> list[str]:
    asked = [Asked(one, 1, BOX) for one in problems(path, how_many)]
    pressed = store.start(press, asked, [BOX])
    assert [one.outcome for one in pressed.subjects] == ["queued"] * how_many
    return [one.job["id"] for one in pressed.subjects if one.job is not None]


def refusal(call, *args) -> FixRefused:
    with pytest.raises(FixRefused) as refused:
        call(*args)
    return refused.value


def everything(path: Path) -> list[tuple]:
    tables = ("fix_jobs", "fix_job_moves", "fix_presses", "fix_limit", "fix_finishes", "fix_finish_moves")
    tables += ("finding_entries",)
    with RackDb(path).read() as conn:
        return [tuple(row) for table in tables for row in conn.execute(f"SELECT * FROM {table}")]


def moves(path: Path, job: str) -> list[tuple]:
    with RackDb(path).read() as conn:
        rows = conn.execute(
            "SELECT event, m.state, m.lineage FROM fix_job_moves m JOIN fix_jobs j ON j.seq = m.job WHERE j.id = ? ORDER BY n",
            (job,),
        )
        return [tuple(row) for row in rows]


# ── The wire's exchange, replayed against the store ──────────────────────────────────────────────────────────────


class Replay:
    """One bridge of a scenario, with the route's half stood in for. `test_fixes_routes.py` replays the same over HTTP."""

    def __init__(self, path: Path) -> None:
        self.path, self.clock, self.ids, self.findings_ids = path, Clock(), count(1), count(1)
        self.now: dict[str, str | None] = {}
        self.next_lineage, self.lessons_are_on = "", True
        self.runs = test_lesson_store.Rack(path.parent)
        self.runs.clock = Clock(0)
        self.runs.store().note_on()
        self.runs.clock = self.clock
        self.open()

    def open(self) -> None:
        db = RackDb(self.path)
        self.findings = FindingStore(db, clock=self.clock, new_id=lambda: f"f-{next(self.findings_ids):012d}")
        self.store = FixStore(
            db,
            lambda job: job,
            clock=self.clock,
            new_id=lambda: f"FIX-{next(self.ids):08d}",
            new_lineage=lambda: self.next_lineage,
            lessons_on=lambda: self.lessons_are_on,
        )
        self.finishes = FixFinishes(self.store)
        self.lessons = self.runs.store(db)

    def live(self, lineage: str | None) -> Mapping[str, LiveSession] | None:
        """The sessions that are there, as far as this one's say goes: `now` of null is a list that cannot be read."""
        now = self.now.get(lineage or "")
        if lineage is not None and now is None:
            return None
        states = {"busy": "busy", "asks": "attention", "idle": "free"}
        return {one: LiveSession("", states[said]) for one, said in self.now.items() if said in states}

    def said(self, job: StoredJob | None) -> dict | None:
        if job is None:
            return None
        said = wire_job(job, self.live(job["lineage"]))
        if said["session"] is not None:
            said["session"]["name"] = job["session"]
        return said

    def closed(self, ids: list[str]) -> dict:
        def close(_name: str, still) -> tuple[int, dict]:
            return 200, {"killed": still()}

        rack = Rack(
            sessions=lambda: self.live(None),
            repositories=list,
            account=lambda: None,
            start=lambda _start: None,
            making=lambda *_job: None,
            tell=lambda *_line: None,
            untell=lambda _session: None,
            close=close,
            pulls=lambda _links: {},
        )
        return FixEngine(self.store, rack).close_sessions(ids)

    def act(self, body: dict) -> dict:
        if body["action"] == "start":
            asked = [Asked(one["id"], one["if_rev"], one["repository"]) for one in body["subjects"]]
            served, finish = EXCHANGE["world"]["repositories"], "finish" in body
            pressed = self.store.start(body["press"], asked, served, finish=finish)
            subjects = [{**one._asdict(), "job": self.said(one.job)} for one in pressed.subjects]
            return {"ok": True, "subjects": subjects, "replayed": pressed.replayed}
        if body["action"] == "stop":
            return {"ok": True, "job": self.said(self.store.stop(body["job"]))}
        if body["action"] == "start_now":
            return {"ok": True, "job": self.said(self.store.start_now(body["job"]))}
        if body["action"] == "stop_queued":
            return {"ok": True, "stopped": self.store.stop_queued()}
        if body["action"] == "limit":
            return {"ok": True, "limit": self.store.set_limit(body["limit"])}
        if body["action"] == "finish":
            return {"ok": True, "job": self.said(self.finishes.want(body["job"], body["on"]))}
        if body["action"] == "finish_off":
            off, left = self.finishes.want_none()
            return {"ok": True, "off": off, "left": left}
        return {"ok": True, **self.closed(body["jobs"])}

    def verb(self, session: dict, body: dict) -> dict:
        lineage = session["lineage"]
        if body["verb"] == "brief":
            job = self.store.of_session(lineage)
            return {"ok": True, "job": job["id"], "repository": job["repository"]}
        if body["verb"] == "ready":
            link, proof = body.get("pr") or body["commit"], body.get("proof")
            said = self.store.ready(lineage, session["name"], link, HEAD, already_merged=proof is not None, proof=proof)
            return {"ok": True, "job": said.job["id"], "pr": said.job["pr"], "replayed": said.replayed}
        said = self.store.cannot(lineage, body["reason"])
        return {"ok": True, "job": said.job["id"], "replayed": said.replayed}

    def read(self, query: str) -> dict:
        asked = dict(parse_qsl(query))
        if "subjects" in asked:
            newest = self.store.newest(asked["subjects"].split(","))
            return {"jobs": [{"subject": subject, "job": self.said(job)} for subject, job in newest]}
        numbers = {name: int(asked.pop(name)) for name in ("limit", "before") if name in asked}
        jobs, before = self.store.page(**asked, **numbers)
        return {"jobs": [self.said(job) for job in jobs], "next_before": before}

    def step(self, step: dict) -> tuple[int, dict] | None:
        self.clock.now = step["at"]
        session = EXCHANGE["sessions"].get(step.get("as"))
        try:
            if "act" in step:
                return 200, self.act(step["act"])
            if "verb" in step:
                return 200, self.verb(session, step["verb"])
            if "read" in step:
                return 200, self.read(step["read"])
            if "count" in step:
                return 200, self.store.counts()
        except FixRefused as refused:
            return refused.status, refused.reply()
        if "claim" in step:
            self.next_lineage = EXCHANGE["sessions"][step["claim"]]["lineage"]
            claimed = self.store.claim()
            return 200, {"job": claimed.job if claimed is not None else None}
        if "finding" in step:
            producer = agent(session["lineage"], session["name"]) if session is not None else None
            return self.finding(step["finding"], producer)
        if "lesson" in step:
            answer = self.lesson(step["lesson"], step.get("as"))
            return answer and (answer[0], test_lesson_store.before_context(answer[1]))
        if "lessons" in step:
            self.lessons_are_on = step["lessons"] == "on"
            return None
        if "finisher" in step:
            self.finisher(**step["finisher"])
            return None
        if "hold" in step:
            self.store.hold({step["hold"]["job"]: step["hold"]["why"]})
            return None
        told = step.get("came") or step["now"]
        lineage = EXCHANGE["sessions"][told["session"]]["lineage"]
        self.now[lineage] = told["now"] if "now" in told else {"up": "busy", "lost": "gone"}[told["event"]]
        if told.get("event") == "up":
            self.store.up(lineage)
        elif told.get("event") == "lost":
            self.store.lost(lineage)
        elif told["now"] == "gone":
            self.store.gone(lineage)
        return None

    def finisher(self, job: str, event: str, why: str = "") -> None:
        (one,) = [one for one in self.finishes.open() if one.job["id"] == job]
        if event == "waits":
            assert self.finishes.wait(one, why)
        elif event == "repair":
            assert self.finishes.ask_repair(one, why, lambda *_told: None, "", "")
        elif event == "sent":
            assert self.finishes.sending(one)
        else:
            self.finishes.merged(one)
            self.finishes.settle(one)

    def lesson(self, step: dict, _who: str | None) -> tuple[int, dict] | None:
        if "end" in step:
            ended = step["end"]
            self.runs.ended(ended["run"], self.clock.now, ended["repository"], ended["title"], ended["friction"])
            return None
        return test_lesson_store.answer(self.runs, self.lessons, step)

    def finding(self, step: dict, producer) -> tuple[int, dict]:
        if "submit" in step:
            return 200, self.findings.capture(test_findings.submission_request(step["submit"]), producer).wire()
        return test_findings.answer(self.findings, None, step)


def at_the_store(step: dict) -> bool:
    """Not what a route refuses for who asks, nor what it asks of the repositories."""
    asked = str(step.get("read")).startswith(("suggest=", "checks="))
    return (step.get("reply") or {}).get("code") != "not_operator" and not asked


@pytest.mark.parametrize("reopened", [False, True], ids=["one bridge", "a restart before every step"])
@pytest.mark.parametrize("scenario", EXCHANGE["scenarios"][:7], ids=lambda scenario: scenario["name"])
def test_the_wire_exchange_replays_against_the_store(path, scenario, reopened):
    """Every status and every reply, field for field, but for a refusal's wording and what the route adds (`at_the_store`)."""
    replay = Replay(path)
    for step in filter(at_the_store, scenario["steps"]):
        if reopened:
            replay.open()
        answer = replay.step(step)
        if "reply" not in step:
            assert answer is None, step["note"]
            continue
        status, reply = answer
        error = reply.pop("error", None)
        written_later = ("problem", "lesson") if step.get("verb") == {"verb": "brief"} else ()
        expected = {name: value for name, value in step["reply"].items() if name not in ("error", *written_later)}
        assert (status, reply) == (step["status"], expected), step["note"]
        assert (error is None) == (status == 200), step["note"]


@pytest.mark.parametrize("link", EXCHANGE["links"], ids=lambda link: link["ref"])
def test_a_pull_request_is_written_the_one_way(link):
    assert wire.fix_pull_request(link["ref"]) == link["pull_request"]
    assert wire.fix_commit(link["ref"]) == link.get("commit")


# ── One press, one job ───────────────────────────────────────────────────────────────────────────────────────────


def test_why_a_job_is_held_is_one_word_wherever_the_file_keeps_it(path):
    store = store_at(path)
    (job,) = queued(store, path)
    for why in (*wire.FIX_HELD, None, *reversed(wire.FIX_HELD), None):
        assert store.hold({job: why}) and not store.hold({job: why})  # written only when it is another
        assert store.jobs([job])[job]["held"] == why and "held_for" not in store.jobs([job])[job]


@pytest.mark.parametrize("why", ["no_account", "pull_open"])
def test_a_job_that_is_held_can_be_claimed_given_back_and_stopped(path, why):
    store = store_at(path)
    (job,) = queued(store, path)
    store.hold({job: why})
    claimed = store.claim(job)
    assert claimed is not None and store.jobs([job])[job]["held"] is None
    store.lost(claimed.lineage, why)
    assert (store.jobs([job])[job]["state"], store.jobs([job])[job]["held"]) == ("queued", why)
    assert store.stop(job)["held"] is None


@pytest.mark.parametrize("decision", ["dismiss", "resolve", "defer"])
def test_a_claim_gives_no_session_to_a_problem_that_was_decided_meanwhile(path, decision):
    store = store_at(path)
    first, second = queued(store, path, 2)
    subject = store.jobs([first])[first]["subject"]
    FindingStore(RackDb(path)).decide_problem(FindingDecision(decision, subject, 1, reason="It is on purpose"))
    assert store.outlook(store.queue().queued).over == [first]
    claimed = store.claim()
    assert claimed is not None and claimed.job == second
    assert store.jobs([first])[first]["state"] == "stopped"
    assert [move[0] for move in moves(path, first)] == ["start", "stop"]
    assert store.claim(first) is None


def test_only_what_is_queued_and_over_is_let_go(path):
    store = store_at(path)
    jobs = queued(store, path, 3)
    store.claim(jobs[0])
    for job in jobs[:2]:
        subject = store.jobs([job])[job]["subject"]
        FindingStore(RackDb(path)).decide_problem(FindingDecision("dismiss", subject, 1, reason="It is on purpose"))
    assert store.let_go(jobs) == 1 and store.let_go(jobs) == 0
    assert [store.jobs([job])[job]["state"] for job in jobs] == ["starting", "stopped", "queued"]
    assert store.outlook([]) == ([], {})


@pytest.mark.parametrize(
    "decision, rest",
    [("defer", "stopped"), ("dismiss", "stopped"), ("resolve", "stopped"), ("reopen", "queued")],
)
def test_a_decision_ends_the_queued_jobs_of_its_problem_and_of_no_other(path, decision, rest):
    store, decisions = store_at(path), FindingStore(RackDb(path))
    about, other, at_work = queued(store, path, 3)
    store.claim(at_work)
    subject, busy = (store.jobs([job])[job]["subject"] for job in (about, at_work))
    if decision == "reopen":  # FIX was pressed on a problem that was put off before
        decisions.transition(FindingDecision("defer", subject, 1, reason="Not now"))
    for each in (subject, busy):
        if each == subject or decision != "reopen":
            decisions.transition(FindingDecision(decision, each, 2 if decision == "reopen" else 1, reason="Because"))
            store.decided(each)
    states = {job: store.jobs([job])[job]["state"] for job in (about, other, at_work)}
    assert states == {about: rest, other: "queued", at_work: "starting"}


def test_later_on_one_report_of_a_problem_that_is_still_open_ends_no_job(path):
    store, decisions = store_at(path), FindingStore(RackDb(path))
    (job,) = queued(store, path)
    subject = store.jobs([job])[job]["subject"]
    member = decisions.capture(report("sub-member-01"), agent(lineage_of(0xA), "rs-dev-a")).id
    decisions.link(FindingLink(member, 1, "repeat", subject))
    decisions.transition(FindingDecision("defer", member, 2, reason="Not now"))
    assert store.decided(member) == 0
    decisions.transition(FindingDecision("defer", subject, 1, reason="Not now"))
    assert store.decided(member) == 1 and store.jobs([job])[job]["state"] == "stopped"


@pytest.mark.parametrize("finish", [False, True])
@pytest.mark.parametrize("grouped", [False, True])
def test_later_ends_only_a_job_that_was_pressed_before_it_also_in_the_same_second(path, grouped, finish):
    """FIX on a problem that is put aside starts, and the time in a job has whole seconds only."""
    store, decisions = store_at(path), FindingStore(RackDb(path), clock=Clock())
    subject, other = problems(path, 2)
    if grouped:
        decisions.link(FindingLink(other, 1, "repeat", subject))
    decisions.clock.now = store.clock.now + 0.4

    def decides(decision: str, rev: int) -> None:
        members = tuple(FindingMember(other, rev + 1) for _ in range(grouped))
        decisions.decide_problem(FindingDecision(decision, subject, rev, "Because", members))

    decides("defer", 1)
    (one,) = store.start("press-000001", [Asked(subject, 2, BOX)], [BOX], finish=finish).subjects
    assert one.job is not None
    # A press that finds the job names it too, and says nothing of when it was asked for.
    again = store.start("press-000002", [Asked(subject, 2, BOX), Asked(problems(path)[0], 1, BOX)], [BOX]).subjects
    assert again[0].outcome == "has_job"
    queued_now = store.queue().queued
    assert store.outlook(queued_now).over == [] and store.decided(subject) == 0
    decides("reopen", 2)
    assert store.outlook(queued_now).over == []
    decides("defer", 3)
    assert store.outlook(queued_now).over == [one.job["id"]]
    assert store.claim(one.job["id"]) is None and store.jobs([one.job["id"]])[one.job["id"]]["state"] == "stopped"


def test_later_on_what_was_grouped_under_a_problem_that_is_put_aside_ends_its_job(path):
    store, decisions = store_at(path), FindingStore(RackDb(path), clock=Clock())
    subject = problems(path)[0]
    decisions.transition(FindingDecision("defer", subject, 1, reason="Not now"))
    (one,) = store.start("press-000001", [Asked(subject, 2, BOX)], [BOX]).subjects
    decisions.clock.now += 60
    member = decisions.capture(report("sub-member-01"), agent(lineage_of(0xA), "rs-dev-a")).id
    decisions.link(FindingLink(member, 1, "repeat", subject))
    assert store.outlook(store.queue().queued).over == []
    decisions.transition(FindingDecision("defer", member, 2, reason="Not now"))
    assert one.job is not None and store.outlook(store.queue().queued).over == [one.job["id"]]


def test_later_on_what_was_no_part_of_the_problem_yet_ends_no_job_of_it(path):
    store, decisions = store_at(path), FindingStore(RackDb(path), clock=Clock())
    subject = problems(path)[0]
    decisions.transition(FindingDecision("defer", subject, 1, reason="Not now"))
    (one,) = store.start("press-000001", [Asked(subject, 2, BOX)], [BOX]).subjects
    decisions.clock.now += 60
    other = decisions.capture(report("sub-member-01"), agent(lineage_of(0xA), "rs-dev-a")).id
    decisions.transition(FindingDecision("defer", other, 1, reason="A fix waits already"))
    decisions.link(FindingLink(other, 2, "repeat", subject))
    queued_now = store.queue().queued
    assert store.outlook(queued_now).over == [] and store.decided(other) == 0
    decisions.decide_problem(FindingDecision("reopen", subject, 2, "Because", (FindingMember(other, 3),)))
    decisions.decide_problem(FindingDecision("defer", subject, 3, "Because", (FindingMember(other, 4),)))
    assert one.job is not None and store.outlook(queued_now).over == [one.job["id"]]


def test_a_start_now_keeps_the_hold_that_is_of_no_pull_request_and_its_first_time(path):
    store = store_at(path)
    (job,) = queued(store, path)
    store.hold({job: "pull_closed"})
    assert store.start_now(job)["held"] is None
    store.hold({job: "not_served"})
    store.clock.now += 60
    assert store.start_now(job)["held"] == "not_served"
    with RackDb(path).read() as conn:
        assert conn.execute("SELECT start_now, held_for FROM fix_jobs").fetchone()[:] == (store.clock.now - 60, None)
    store.stop(job)
    assert refusal(store.start_now, job).reply()["state"] == "stopped"


#: What a bridge from before `held_for` writes of a job: its claim, its hold and its stop.
OLDER_WRITES = {
    "claim": "UPDATE fix_jobs SET held = NULL, lineage = 'l', session = 's', started_at = 9, state = 'starting', settled_at = NULL",
    "hold": "UPDATE fix_jobs SET held = 'no_account' WHERE state = 'queued' AND held IS NOT 'no_account'",
    "stop": "UPDATE fix_jobs SET held = NULL, state = 'stopped', settled_at = 9",
}


@pytest.mark.parametrize(
    "write, stands", [("claim", ("starting", None)), ("hold", ("queued", "no_account")), ("stop", ("stopped", None))]
)
def test_an_older_bridge_can_move_a_job_that_waits_for_a_pull_request(path, write, stands):
    store = store_at(path)
    (job,) = queued(store, path)
    store.hold({job: "pull_open"})
    with RackDb(path).write() as conn:
        conn.execute(OLDER_WRITES[write])
    now = store.jobs([job])[job]
    assert (now["state"], now["held"]) == stands


def test_an_id_that_is_taken_is_not_given_again(path):
    ids = iter(["FIX-00000001", "FIX-00000001", "FIX-00000002"])
    store = FixStore(RackDb(path), lambda job: job, new_id=lambda: next(ids))
    assert queued(store, path, 2) == ["FIX-00000001", "FIX-00000002"]


def test_a_press_that_made_no_job_is_not_kept(path):
    store = store_at(path)
    (one,) = problems(path)
    before = everything(path)
    assert [o.outcome for o in store.start("press-000001", [Asked(one, 9, BOX)], [BOX]).subjects] == ["stale_rev"]
    assert everything(path) == before
    # So its id is free for what the page shows after that.
    again = store.start("press-000001", [Asked(one, 1, BOX)], [BOX])
    assert (again.replayed, again.subjects[0].outcome) == (False, "queued")


def test_a_lesson_is_off_while_nobody_says_that_they_are_on(path):
    (said,) = store_at(path).start("press-000001", [Asked("L-00000001", 1, BOX)], [BOX]).subjects
    assert said == ("L-00000001", "off", None)


def test_no_more_jobs_than_the_wire_allows(path, monkeypatch):
    monkeypatch.setattr(wire, "FIX_JOBS_MAX", 2)
    store = store_at(path)
    asked = [Asked(one, 1, BOX) for one in problems(path, 3)]
    assert [one.outcome for one in store.start("press-000001", asked, [BOX]).subjects] == ["queued", "queued", "full"]
    store.stop_queued()  # a settled job is a job still: none is ever removed
    assert [one.outcome for one in store.start("press-000002", asked[:1], [BOX]).subjects] == ["full"]


def full_of_claims(path: Path, finding: str) -> None:
    store, b = FindingStore(RackDb(path), clock=Clock()), agent(lineage_of(0xB), "rs-dev-b")
    for n in range(FINDING_CLAIMS_MAX):
        store.claim(FindingFixClaim(f"sub-claim-{n:04d}", finding, f"https://github.com/sample-org/recipe-box/pull/{n + 100}"), b)


def test_a_problem_with_no_room_for_a_claim_gets_no_job(path):
    (one,) = problems(path)
    full_of_claims(path, one)
    rev = FindingStore(RackDb(path)).detail(test_findings.FindingDetailRead(one, None)).finding.rev
    (said,) = store_at(path).start("press-000001", [Asked(one, rev, BOX)], [BOX]).subjects
    assert said.outcome == "full" and said.job is None


def test_a_claim_that_finds_no_room_leaves_the_job_working(path):
    store = store_at(path)
    (job,) = queued(store, path)
    claimed = store.claim()
    store.up(claimed.lineage)
    full_of_claims(path, store.jobs([job])[job]["subject"])
    assert refusal(store.ready, claimed.lineage, "wt", PULL).code == "full"
    assert (store.jobs([job])[job]["state"], store.jobs([job])[job]["pr"]) == ("working", None)


# ── Two at once ──────────────────────────────────────────────────────────────────────────────────────────────────


def race(path: Path, first, second) -> tuple[object, object]:
    """`first(store)` stops just before its COMMIT; `second(store)` starts meanwhile on a store of its own and must wait."""
    held, results = HeldDb(path), {}

    def run(name, call, store):
        try:
            results[name] = call(store)
        except FixRefused as refused:
            results[name] = refused

    one = threading.Thread(target=run, args=("one", first, store_at(path, held)))
    one.start()
    assert held.inside.wait(10)
    two = threading.Thread(target=run, args=("two", second, store_at(path, prefix="1")))
    two.start()
    two.join(0.3)
    assert two.is_alive(), "the second writer waits for the first one's transaction"
    held.release.set()
    one.join(10)
    two.join(10)
    return results["one"], results["two"]


def test_two_presses_at_once_start_one_job(path):
    asked = [Asked(one, 1, BOX) for one in problems(path)]
    one, two = race(path, lambda s: s.start("press-000001", asked, [BOX]), lambda s: s.start("press-000002", asked, [BOX]))
    assert (one.subjects[0].outcome, two.subjects[0].outcome) == ("queued", "has_job")
    assert one.subjects[0].job == two.subjects[0].job


def test_the_same_press_twice_at_once_is_one_press(path):
    asked = [Asked(one, 1, BOX) for one in problems(path)]
    one, two = race(path, lambda s: s.start("press-000001", asked, [BOX]), lambda s: s.start("press-000001", asked, [BOX]))
    assert (one.replayed, two.replayed) == (False, True) and one.subjects == two.subjects


def test_two_claims_at_once_take_two_jobs_and_never_more_than_the_limit(path):
    store = store_at(path)
    first, second = queued(store, path, 2)
    one, two = race(path, lambda s: s.claim(), lambda s: s.claim())
    assert (one.job, two.job) == (first, second)
    assert race(path, lambda s: s.claim(first), lambda s: s.claim(first)) == (None, None)


def test_the_last_free_place_is_taken_once(path):
    store = store_at(path)
    jobs = queued(store, path, 2)
    store.set_limit(1)
    one, two = race(path, lambda s: s.claim(jobs[0]), lambda s: s.claim(jobs[1]))
    assert (one.job, two) == (jobs[0], None)


def test_a_stop_and_a_claim_at_once_are_one_after_the_other(path):
    store = store_at(path)
    (job,) = queued(store, path)
    stopped, claimed = race(path, lambda s: s.stop(job), lambda s: s.claim(job))
    assert (stopped["state"], claimed) == ("stopped", None)


# ── What a session says ──────────────────────────────────────────────────────────────────────────────────────────


def test_a_verb_proves_that_the_session_is_up_even_when_it_is_refused(path):
    store = store_at(path)
    (job,) = queued(store, path)
    claimed = store.claim()
    assert refusal(store.ready, claimed.lineage, "wt", "https://example.org/12").code == "not_a_pull_request"
    assert store.jobs([job])[job]["state"] == "working"


def test_ready_and_its_claim_are_one_write(path, monkeypatch):
    store = store_at(path)
    (job,) = queued(store, path)
    claimed = store.claim()
    store.up(claimed.lineage)
    before = everything(path)

    def breaks(*_args):
        raise sqlite3.OperationalError("disk I/O error")

    with monkeypatch.context() as patched:
        patched.setattr(FindingStore, "claim_in", breaks)
        with pytest.raises(sqlite3.OperationalError):
            store.ready(claimed.lineage, "wt", PULL)
    assert everything(path) == before
    assert store.ready(claimed.lineage, "wt", PULL).job["pr"] == PULL
    assert moves(path, job)[-1] == ("ready", "ready", claimed.lineage)


def test_a_claim_that_is_refused_for_another_reason_is_not_called_full(path, monkeypatch):
    store = store_at(path)
    queued(store, path)
    lineage = store.claim().lineage

    def refuses(*_args):
        raise FindingRefused("no_writer", "a fix is claimed by a session")

    monkeypatch.setattr(FindingStore, "claim_in", refuses)
    with pytest.raises(FindingRefused):
        store.ready(lineage, "wt", PULL)
    with pytest.raises(ValueError):
        FixRefused("zebra", "not a refusal of the wire")


def test_a_store_with_no_room_for_a_claim_starts_no_job(path, monkeypatch):
    (one,) = problems(path)
    monkeypatch.setattr(findings, "FINDING_STORE_MAX_BYTES", 1)
    (said,) = store_at(path).start("press-000001", [Asked(one, 1, BOX)], [BOX]).subjects
    assert said.outcome == "full"


def test_a_refusal_quotes_nothing_it_was_given(path):
    store = store_at(path)
    queued(store, path)
    lineage = store.claim().lineage
    for refused in (
        refusal(store.stop, "zebra"),
        refusal(store.ready, lineage, "zebra", "https://zebra.example.org/pull/1"),
        refusal(store.cannot, "zebra", "zebra"),
    ):
        assert "zebra" not in json.dumps(refused.reply())


def test_the_session_of_an_earlier_start_holds_no_job(path):
    store = store_at(path)
    (job,) = queued(store, path)
    early = store.claim().lineage
    store.lost(early, "failed")
    assert store.jobs([job])[job]["held"] == "failed"
    late = store.claim().lineage
    assert store.up(early) is None and refusal(store.ready, early, "wt", PULL).code == "no_job"
    assert store.jobs([job])[job]["lineage"] == late and store.jobs([job])[job]["held"] is None


# ── What nothing can change ──────────────────────────────────────────────────────────────────────────────────────


def test_the_history_says_every_move(path):
    store = store_at(path)
    (job,) = queued(store, path)
    first = store.claim().lineage
    store.lost(first)
    second = store.claim().lineage
    store.up(second)
    store.gone(second)
    assert moves(path, job) == [
        ("start", "queued", None),
        ("claim", "starting", first),
        ("lost", "queued", first),
        ("claim", "starting", second),
        ("up", "working", second),
        ("gone", "ended", second),
    ]


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM fix_jobs",
        "DELETE FROM fix_job_moves",
        "DELETE FROM fix_presses",
        "UPDATE fix_job_moves SET at = 1",
        "UPDATE fix_presses SET body = '[]'",
        "UPDATE fix_jobs SET subject = 'f-000000000009'",
        "UPDATE fix_jobs SET repository = 'other'",
        "UPDATE fix_jobs SET state = 'working', held = NULL WHERE state = 'queued'",
        "UPDATE fix_jobs SET state = 'queued', settled_at = NULL WHERE state = 'stopped'",
        "UPDATE fix_jobs SET pr = 'https://github.com/a/b/pull/9' WHERE state = 'ready'",
        "UPDATE fix_jobs SET held = 'failed' WHERE state = 'ready'",
        "INSERT INTO fix_limit (one, at_once) VALUES (1, 7)",
        "INSERT INTO fix_jobs (id, subject, repository, state, at) SELECT 'FIX-ffffffff', subject, 'x', 'queued', 1"
        " FROM fix_jobs WHERE state = 'queued'",
    ],
)
def test_the_file_refuses_what_the_store_never_does(path, statement):
    store = store_at(path)
    jobs = queued(store, path, 3)
    claimed = store.claim(jobs[0])
    store.ready(claimed.lineage, "wt", PULL)
    store.stop(jobs[1])
    before = everything(path)
    with pytest.raises(sqlite3.IntegrityError), RackDb(path).write() as conn:
        conn.execute(statement)
    assert everything(path) == before


def test_every_session_a_job_ever_had_is_known(path):
    """session_tell.py asks: the one that was lost is no job's now, and still takes no message."""
    store = store_at(path)
    (job,) = queued(store, path)
    assert store.lineages() == set()
    first = store.claim(job)
    store.lost(first.lineage)
    second = store.claim(job)
    assert first.lineage != second.lineage and store.lineages() == {first.lineage, second.lineage}


def test_the_file_knows_the_moves_of_the_wire():
    """The trigger's list is written out in SQL, where the wire's cannot be read."""
    (rung,) = [rung for rung in rack_db.MIGRATIONS if "CREATE TABLE fix_jobs " in rung]
    listed = {pair for line in rung.splitlines() for pair in line.replace("'", "").replace(",", " ").split() if ">" in pair}
    said = {f"{old}>{new}" for change in wire.FIX_CHANGES.values() for old, new in change.items() if old != new}
    assert {pair for pair in listed if pair[0].isalpha()} == said


def test_a_rack_db_from_before_the_store_is_migrated_in_place_and_reopens(path):
    (before,) = [n for n, rung in enumerate(rack_db.MIGRATIONS) if "CREATE TABLE fix_jobs " in rung]
    conn = sqlite3.connect(path, isolation_level=None)
    for step, script in enumerate(rack_db.MIGRATIONS[:before]):
        conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {step + 1};\nCOMMIT;")
    conn.execute(
        "INSERT INTO lead_runs (id, title, lead_identity, parallel_max, spawn_cap, state, created_at)"
        " VALUES ('R0101-ab12', 'written before', 'x', 2, 4, 'open', 0)"
    )
    conn.close()
    store = store_at(path)
    assert store.queue() == ([], [], wire.FIX_LIMIT_DEFAULT)
    (job,) = queued(store, path)
    for _ in range(2):  # opened twice more, each time as a new bridge
        with RackDb(path).read() as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == rack_db.SCHEMA_VERSION
            assert conn.execute("SELECT title FROM lead_runs").fetchone()[0] == "written before"
            assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert store_at(path).queue().queued[0]["id"] == job


def test_a_finding_claim_of_a_session_is_as_it_was(path):
    """`claim` and `claim_in` are one rule: what a session claims by itself is refused and stored as before."""
    (one,) = problems(path)
    full_of_claims(path, one)
    with pytest.raises(FindingRefused):
        FindingStore(RackDb(path)).claim(FindingFixClaim("sub-claim-9999", one, PULL), agent(lineage_of(0xC), "rs-dev-c"))
