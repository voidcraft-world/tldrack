"""Reviews' store (review_store.py): the wire's audits replayed step for step, one attempt per click, one end per attempt,
no second send after a restart, reports that outlive their session, room that is kept from the start, and a rack.sqlite
from before the store that migrates in place."""

from __future__ import annotations

import json
import sqlite3
from itertools import count
from pathlib import Path

import pytest
from test_findings import CutDb, race
from test_shared_memory import Clock

from tldrack import rack_db, review_store
from tldrack.closed_sessions import ClosedSessionStore
from tldrack.rack_db import RackDb
from tldrack.review_store import (
    AUDIT_ROOM_BYTES,
    REVIEW_STATES,
    SAVE_ROOM_BYTES,
    STATUS_ROOM_BYTES,
    NoReportEnd,
    ReportEnd,
    ReviewDetail,
    ReviewStatus,
    ReviewStore,
)
from tldrack.review_wire import REVIEW_CONCERNS_MAX, REVIEW_ID_RE, REVIEW_REPORT_MAX_BYTES, ReviewRefused
from tldrack.session_records import RECORD_MAX_AGE_DAYS

FIXTURE = json.loads((Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/reviews.json").read_text(encoding="utf-8"))
AUDITS = FIXTURE["audits"]
TARGET = AUDITS["unsaved"]["review"]["target"]
DIGEST = AUDITS["unsaved"]["review"]["evidence_digest"]
USAGE = AUDITS["unsaved"]["review"]["usage"]
MISSING = "audit-ffffffffffff"
NOW = 1_797_000_000.0


def ending(name: str = "unsaved", **changes) -> ReportEnd:
    """The end of a fixture audit that has a report."""
    review, report = AUDITS[name]["review"], AUDITS[name]["report"]
    return ReportEnd(**{"report": report, "counts": review["counts"], "usage": review["usage"], **changes})


def store_at(path: Path, db: RackDb | None = None, prefix: str = "0", clock: Clock | None = None) -> ReviewStore:
    """A store on its own RackDb: its own lock and its own connections, as another process has."""
    ids = count(1)
    return ReviewStore(db or RackDb(path), clock=clock or Clock(NOW), new_id=lambda: f"audit-{prefix}{next(ids):011d}")


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "rack.sqlite"


@pytest.fixture
def store(path: Path) -> ReviewStore:
    return store_at(path)


def start(store: ReviewStore, **target) -> ReviewStatus:
    write = store.reserve({**TARGET, **target}, label="rs-dev-a", model="opus")
    assert write.changed
    return write.review


def running(store: ReviewStore, **target) -> str:
    """An attempt that was sent."""
    audit = start(store, **target).id
    store.pin(audit, DIGEST)
    assert store.send(audit).changed
    return audit


def finished(store: ReviewStore) -> str:
    audit = running(store)
    assert store.finish(audit, ending()).changed
    return audit


def everything(path: Path) -> list[tuple]:
    """Every stored row of both tables: what "nothing was stored" is checked against."""
    with RackDb(path).read() as conn:
        rows = conn.execute("SELECT * FROM review_audits").fetchall() + conn.execute("SELECT * FROM review_reports").fetchall()
    return [tuple(row) for row in rows]


# ── The wire's audits, replayed ───────────────────────────────────────────────────────────────────────────────


class Replay:
    """Walks a store to the audits of the fixture and compares each one as the wire has it."""

    def __init__(self, path: Path, reopened: bool) -> None:
        self.path, self.reopened, self.clock, self.next_id = path, reopened, Clock(), ""
        self.store = self.opened()

    def opened(self) -> ReviewStore:
        return ReviewStore(RackDb(self.path), clock=self.clock, new_id=lambda: self.next_id)

    def at(self, now: float) -> ReviewStore:
        if self.reopened:
            self.store = self.opened()
        self.clock.now = now
        return self.store

    def fill_to(self, seq: int) -> None:
        """Audits of other work, so the next one has the fixture's `seq`."""
        for n in range(1, seq):
            self.next_id = f"audit-f{n:011d}"
            self.at(1.0).reserve({**TARGET, "turn": f"turn-other-{n}"}, label="rs-dev-b", model="opus")

    def reserve(self, review: dict) -> None:
        self.next_id = review["id"]
        store = self.at(review["requested_at"])
        if review["rerun_of"] is None:
            write = store.reserve(review["target"], label=review["label"], model=review["model"])
        else:
            write = store.rerun(review["rerun_of"], model=review["model"])
        assert write.changed

    def send(self, review: dict) -> None:
        assert self.at(review["sent_at"]).pin(review["id"], review["evidence_digest"]).changed
        assert self.at(review["sent_at"]).send(review["id"]).changed

    def end(self, name: str) -> None:
        review, report = AUDITS[name]["review"], AUDITS[name]["report"]
        end = NoReportEnd(review["reason"], review["usage"]) if report is None else ending(name)
        assert self.at(review["ended_at"]).finish(review["id"], end).changed

    def matches(self, name: str) -> None:
        review, report = AUDITS[name]["review"], AUDITS[name]["report"]
        now = review["freshness"]["checked_at"]
        self.at(now).mark_freshness(review["id"], review["freshness"])
        assert self.at(now).detail(review["id"]).wire() == {"review": review, "report": report}, name
        assert self.at(now).status(review["id"]).wire() == review, name


@pytest.fixture(params=[False, True], ids=["one bridge", "a restart before every step"])
def replay(request, path) -> Replay:
    return Replay(path, request.param)


@pytest.mark.parametrize("name", ["clean", "missing_proof", "evidence_missing"])
def test_a_first_attempt_ends_as_the_wire_says(replay, name):
    review = AUDITS[name]["review"]
    replay.fill_to(review["seq"])
    replay.reserve(review)
    if review["sent_at"] is not None:
        replay.send(review)
    replay.end(name)
    replay.matches(name)
    if name == "clean":
        replay.matches("source_gone")


def test_three_attempts_at_one_target_replay_from_the_cancel_to_the_stale_report(replay):
    audits = {name: AUDITS[name]["review"] for name in AUDITS}
    replay.fill_to(audits["cancelled"]["seq"])
    replay.reserve(audits["cancelled"])
    replay.send(audits["cancelled"])
    assert replay.at(audits["cancelled"]["ended_at"]).cancel(audits["cancelled"]["id"]).changed
    replay.matches("cancelled")

    replay.reserve(audits["interrupted"])
    replay.send(audits["interrupted"])
    closed = replay.at(audits["interrupted"]["ended_at"]).recover()
    assert audits["interrupted"]["id"] in [audit.id for audit in closed]
    replay.matches("interrupted")

    replay.reserve(audits["reserved"])
    replay.matches("reserved")
    replay.send(audits["running"])
    replay.matches("running")

    audit = audits["unsaved"]["id"]
    replay.end("unsaved")
    for save in audits["unsaved"]["saves"]:
        replay.store.mark_unsaved(audit, save["concern"], save["reason"])
    replay.matches("unsaved")
    for name in ("partly_saved", "stale"):
        for save in audits[name]["saves"]:
            if save["state"] == "saved":
                replay.store.mark_saved(audit, save["concern"], finding=save["finding"], rev=save["rev"])
            else:
                replay.store.mark_unsaved(audit, save["concern"], save["reason"])
        replay.matches(name)

    page = replay.store.history(TARGET["lineage"], limit=3)
    assert [(review.attempt, review.rerun_of, review.reason) for review in page.reviews] == [
        (3, audits["interrupted"]["id"], None),
        (2, audits["cancelled"]["id"], "interrupted"),
        (1, None, "cancelled"),
    ]


# ── One attempt per click ─────────────────────────────────────────────────────────────────────────────────────


def test_two_starts_at_once_make_one_attempt(path):
    def click(prefix):
        return lambda db: store_at(path, db, prefix).reserve(TARGET, label="rs-dev-a", model="opus")

    first, second = race(path, click("a"), click("b"))
    assert first.changed and not second.changed
    assert first.review == second.review
    assert len(store_at(path).history().reviews) == 1


def test_two_reruns_at_once_make_one_attempt(path, store):
    before = finished(store)
    first, second = race(
        path,
        lambda db: store_at(path, db, "a").rerun(before, model="opus"),
        lambda db: store_at(path, db, "b").rerun(before, model="sonnet"),
    )
    assert (first.changed, second.changed) == (True, False)
    assert second.review == first.review and (first.review.attempt, first.review.rerun_of) == (2, before)


def test_starts_of_two_targets_at_once_are_two_attempts(path):
    first, second = race(
        path, lambda db: start(store_at(path, db, "a")), lambda db: start(store_at(path, db, "b"), turn="turn-a-9")
    )
    assert [(review.seq, review.id, review.attempt) for review in (first, second)] == [(1, first.id, 1), (2, second.id, 1)]


def test_a_start_answers_with_the_newest_attempt_in_any_state(store):
    first = start(store).id

    def again():
        return store.reserve(TARGET, label="another name", model="sonnet")

    assert not again().changed
    store.cancel(first)
    assert (again().changed, again().review.id) == (False, first)
    second = store.rerun(first, model="sonnet").review
    assert (again().changed, again().review) == (False, second)
    assert (second.model, second.label) == ("sonnet", "rs-dev-a")


def test_a_rerun_waits_for_the_end_and_follows_only_the_newest(store):
    first = running(store)
    assert store.rerun(first, model="opus").changed is False
    store.cancel(first)
    second = store.rerun(first, model="opus").review.id
    store.cancel(second)
    late = store.rerun(first, model="opus")
    assert (late.changed, late.review.id) == (False, second), "a rerun of an older attempt starts nothing"
    assert store.rerun(second, model="opus").review.attempt == 3


@pytest.mark.parametrize("field", ["lineage", "conversation", "turn", "scope", "revision"])
def test_work_that_differs_in_one_field_is_another_target(store, field):
    other = {"lineage": "b0b0b0b0-0000-4000-8000-00000000000b", "scope": "commit", "revision": "d1" * 20}.get(field, "other")
    first, second = start(store), start(store, **{field: other})
    assert (second.attempt, second.rerun_of) == (1, None)
    assert store.latest(TARGET).id == first.id and store.latest({**TARGET, field: other}).id == second.id
    assert store.latest({**TARGET, "turn": "turn-never-reviewed"}) is None


def test_an_id_is_the_wires_and_never_given_twice(path):
    taken = iter(["audit-000000000001", "audit-000000000001", "audit-000000000002"])
    store = ReviewStore(RackDb(path), new_id=lambda: next(taken))
    assert [start(store).id, start(store, turn="other").id] == ["audit-000000000001", "audit-000000000002"]
    assert REVIEW_ID_RE.fullmatch(start(ReviewStore(RackDb(path)), turn="made").id)


# ── One end per attempt ───────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("cancel_first", [True, False], ids=["the cancel lands first", "the answer lands first"])
def test_a_cancel_against_an_answer_has_one_winner(path, store, cancel_first):
    audit = running(store)
    moves = [lambda db: store_at(path, db).cancel(audit), lambda db: store_at(path, db).finish(audit, ending())]
    first, second = race(path, *(moves if cancel_first else reversed(moves)))
    assert (first.changed, second.changed) == (True, False)
    assert second.review == first.review
    detail = store.detail(audit)
    if cancel_first:
        assert (detail.review.state, detail.review.reason, detail.review.saves, detail.report) == (
            "incomplete",
            "cancelled",
            (),
            None,
        )
    else:
        assert (detail.review.state, detail.review.reason, detail.report) == ("complete", None, AUDITS["unsaved"]["report"])


def test_a_cancel_against_a_send_never_lets_a_cancelled_attempt_out(path, store):
    audit = start(store).id
    store.pin(audit, DIGEST)
    first, second = race(path, lambda db: store_at(path, db).cancel(audit), lambda db: store_at(path, db).send(audit))
    assert (first.changed, second.changed) == (True, False)
    assert (second.review.state, second.review.sent_at) == ("incomplete", None)


def test_one_attempt_is_sent_once(path, store):
    audit = start(store).id
    store.pin(audit, DIGEST)
    first, second = race(path, lambda db: store_at(path, db).send(audit), lambda db: store_at(path, db).send(audit))
    assert (first.changed, second.changed) == (True, False)


def test_an_answer_to_an_old_attempt_never_lands_on_the_new_one(path, store):
    old = running(store)
    store.cancel(old)
    new = store.rerun(old, model="opus").review.id
    store.pin(new, DIGEST)
    store.send(new)
    before = everything(path)
    assert store.finish(old, ending()).changed is False
    assert store.pin(old, DIGEST).changed is False
    assert everything(path) == before
    assert store.status(new).state == "running"


def test_an_end_says_what_was_used_and_never_calls_the_unknown_zero(store):
    audit = running(store)
    assert store.finish(audit, NoReportEnd("limit_reached", USAGE)).review.usage == USAGE
    other = running(store, turn="other")
    assert store.finish(other, NoReportEnd("timeout")).review.usage is None


# ── A restart ─────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_reopened_file_has_each_attempt_where_it_was(path):
    store = store_at(path)
    reserved, sent = start(store, turn="reserved").id, running(store, turn="sent")
    done = finished(store)
    states = {audit: store_at(path).status(audit).state for audit in (reserved, sent, done)}
    assert states == {reserved: "reserved", sent: "running", done: "complete"}
    assert store_at(path).detail(done) == store.detail(done)


def test_a_restart_closes_what_was_open_and_sends_nothing_again(path):
    store = store_at(path)
    reserved, sent, done = start(store, turn="reserved").id, running(store, turn="sent"), finished(store)
    finished_as = store.detail(done)

    after = store_at(path, prefix="b", clock=Clock(NOW + 60))
    assert [(audit.id, audit.state, audit.reason) for audit in after.recover()] == [
        (reserved, "incomplete", "interrupted"),
        (sent, "incomplete", "interrupted"),
    ]
    assert after.status(reserved).sent_at is None, "nothing was used"
    assert (after.status(sent).sent_at, after.status(sent).usage) == (NOW, None), "it may have been charged"
    assert after.detail(done) == finished_as
    assert after.recover() == ()
    assert len(after.history().reviews) == 3, "no attempt was made for the operator"

    for audit in (reserved, sent):
        assert after.send(audit).changed is False, "an interrupted attempt is never sent"
    assert after.finish(sent, ending()).changed is False, "and its late answer is dropped"
    again = after.reserve({**TARGET, "turn": "sent"}, label="rs-dev-a", model="opus")
    assert (again.changed, again.review.id) == (False, sent), "a start shows it; only a rerun makes another"
    assert after.rerun(sent, model="opus").changed


@pytest.mark.parametrize("step", ["reserve", "pin", "send", "finish", "cancel", "recover", "freshness", "save"])
def test_a_write_that_fails_leaves_the_attempt_as_it_was(path, store, step):
    """The body ran and the COMMIT did not: a full disk, a killed process."""
    sent, pinned, done = running(store, turn="sent"), start(store, turn="pinned").id, finished(store)
    fresh = start(store, turn="fresh").id
    store.pin(pinned, DIGEST)
    before, cut = everything(path), store_at(path, CutDb(path), "c")
    writes = {
        "reserve": lambda: start(cut, turn="new"),
        "pin": lambda: cut.pin(fresh, DIGEST),
        "send": lambda: cut.send(pinned),
        "finish": lambda: cut.finish(sent, ending(report={**AUDITS["unsaved"]["report"], "target": {**TARGET, "turn": "sent"}})),
        "cancel": lambda: cut.cancel(sent),
        "recover": cut.recover,
        "freshness": lambda: cut.mark_freshness(done, {"state": "unknown", "checked_at": NOW}),
        "save": lambda: cut.mark_unsaved(done, "concern-1", "off"),
    }
    with pytest.raises(OSError, match="no space left"):
        writes[step]()
    assert everything(path) == before


# ── History without its session ───────────────────────────────────────────────────────────────────────────────


def test_a_report_is_read_by_its_id_after_its_session_left_the_closed_list(path, tmp_path):
    clock = Clock(NOW)
    closed = ClosedSessionStore(tmp_path / "closed.json", clock=clock)
    record = {"cwd": str(tmp_path), "profile": "claude", "kind": "claude", "agent_session_id": TARGET["conversation"]}
    closed.add("rs-dev-a", record, "killed")
    audit = finished(store_at(path, clock=clock))
    assert len(closed.entries()) == 1

    clock.now += (RECORD_MAX_AGE_DAYS + 1) * 86_400
    assert closed.entries() == []
    later = store_at(path, prefix="b", clock=clock)
    later.recover()
    later.mark_freshness(audit, {"state": "unknown", "checked_at": clock.now})
    detail = later.detail(audit)
    assert detail.report == AUDITS["unsaved"]["report"]
    assert (detail.review.state, detail.review.freshness["state"], detail.review.target) == ("complete", "unknown", TARGET)
    assert [review.id for review in later.history(TARGET["lineage"]).reviews] == [audit]


def test_work_that_moved_keeps_its_report_and_gets_a_review_of_its_own(store):
    old = finished(store)
    moved = {"state": "stale", "checked_at": NOW + 5, "moved": "evidence", "now": TARGET["revision"]}
    stale = store.mark_freshness(old, moved).review
    assert (stale.state, stale.freshness, stale.target) == ("complete", moved, TARGET)
    new = start(store, revision="d1" * 20)
    assert (new.attempt, new.freshness["state"]) == (1, "current")
    assert store.detail(old) == ReviewDetail(stale, AUDITS["unsaved"]["report"])


def test_a_stale_label_is_not_lost_to_a_closed_session_or_a_late_check(store):
    audit = finished(store)
    stale = {"state": "stale", "checked_at": NOW + 10, "moved": "turn", "now": None}
    assert store.mark_freshness(audit, stale).changed
    for later in ({"state": "unknown", "checked_at": NOW + 20}, {"state": "current", "checked_at": NOW + 9}):
        write = store.mark_freshness(audit, later)
        assert (write.changed, write.review.freshness) == (False, stale)
    back = {"state": "current", "checked_at": NOW + 30}
    assert store.mark_freshness(audit, back).review.freshness == back, "the commit was put back"


def test_pages_under_writes_skip_nothing_and_repeat_nothing(store):
    made = [start(store, turn=f"turn-{n}").id for n in range(5)]
    first = store.history(limit=2)
    start(store, turn="turn-new")
    store.cancel(made[0])
    second = store.history(limit=2, before=first.next_before)
    third = store.history(limit=2, before=second.next_before)
    assert [review.id for page in (first, second, third) for review in page.reviews] == made[::-1]
    assert (first.next_before, second.next_before, third.next_before) == (4, 2, None)
    assert third.wire() == {"reviews": [store.status(made[0]).wire()], "next_before": None}
    assert store.history(limit=1, before=2).next_before is None, "a page that ends exactly has no cursor"


def test_a_page_is_of_one_lineage_when_asked(store):
    other = "b0b0b0b0-0000-4000-8000-00000000000b"
    mine, theirs = start(store).id, start(store, lineage=other).id
    assert [[review.id for review in store.history(lineage).reviews] for lineage in (TARGET["lineage"], other, None)] == [
        [mine],
        [theirs],
        [theirs, mine],
    ]


def test_only_a_detail_reads_report_text(path, store):
    audit = finished(store)
    with RackDb(path).write() as conn:
        conn.execute("DROP TABLE review_reports")
    assert store.status(audit).unsaved == store.history().reviews[0].unsaved == store.latest(TARGET).unsaved
    with pytest.raises(sqlite3.OperationalError):
        store.detail(audit)


def test_a_report_with_the_worth_of_its_list_is_kept_and_an_older_one_reads_as_it_was(path, store):
    said = {"over": "turn", "complete": True, "whole_work": False}
    end, ids = ending("unsaved"), []
    for turn, more in (("turn-old", {}), ("turn-new", {"changed_files": said})):
        target = {**end.report["target"], "turn": turn}
        audit = store.reserve(target, label="rs-dev-a", model="opus").review.id
        store.pin(audit, "sha256:" + "e" * 64)
        store.send(audit)
        assert store.finish(audit, ReportEnd({**end.report, "target": target, **more}, end.counts, end.usage)).changed
        ids.append(audit)
    before, after = (ReviewStore(RackDb(path)).detail(audit).report for audit in ids)
    assert "changed_files" not in before and after["changed_files"] == said


def test_an_id_that_is_not_there_reads_as_none_and_refuses_a_write(store):
    assert store.status(MISSING) is None
    assert store.detail(MISSING).wire() == {"review": None, "report": None}
    for write in (
        lambda: store.rerun(MISSING, model="opus"),
        lambda: store.pin(MISSING, DIGEST),
        lambda: store.send(MISSING),
        lambda: store.cancel(MISSING),
        lambda: store.mark_freshness(MISSING, {"state": "unknown", "checked_at": NOW}),
        lambda: store.mark_unsaved(MISSING, "concern-1", "off"),
    ):
        with pytest.raises(ReviewRefused) as refused:
            write()
        assert (refused.value.status, refused.value.reply()["code"]) == (422, "unknown_review")


# ── Saves ─────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_new_report_is_unsaved_until_a_receipt_says_otherwise(path, store):
    audit = finished(store)
    assert store.status(audit).unsaved == ("concern-1", "concern-2")
    assert {save["reason"] for save in store_at(path).status(audit).saves} == {"not_tried"}
    store.mark_unsaved(audit, "concern-1", "off")
    store.mark_saved(audit, "concern-2", finding="f-000000000001", rev=1)
    assert store_at(path).status(audit).unsaved == ("concern-1",)


def test_a_saved_defect_stays_saved_with_its_first_receipt(store):
    audit = finished(store)
    saved = store.mark_saved(audit, "concern-1", finding="f-000000000001", rev=4).review
    assert store.mark_unsaved(audit, "concern-1", "unreachable").changed is False
    assert store.mark_saved(audit, "concern-1", finding="f-000000000001", rev=4).changed is False
    assert store.status(audit) == saved


def test_two_saves_at_once_keep_both(path, store):
    audit = finished(store)
    race(
        path,
        lambda db: store_at(path, db).mark_saved(audit, "concern-1", finding="f-000000000001", rev=1),
        lambda db: store_at(path, db).mark_saved(audit, "concern-2", finding="f-000000000002", rev=1),
    )
    assert store.status(audit).unsaved == ()


# ── Room ──────────────────────────────────────────────────────────────────────────────────────────────────────


def largest_end() -> ReportEnd:
    """A report of exactly the cap, with a save for every concern it can hold."""
    report = AUDITS["unsaved"]["report"]
    concerns = [{**report["concerns"][0], "id": f"concern-{n + 1}"} for n in range(REVIEW_CONCERNS_MAX)]
    tasks = [{**report["tasks"][0], "text": ""}]
    size = len(json.dumps({**report, "concerns": concerns, "tasks": tasks}, separators=(",", ":"), ensure_ascii=False).encode())
    tasks[0]["text"] = "x" * (REVIEW_REPORT_MAX_BYTES - size)
    counts = {**AUDITS["unsaved"]["review"]["counts"], "defects": REVIEW_CONCERNS_MAX}
    return ending(report={**report, "concerns": concerns, "tasks": tasks}, counts=counts)


@pytest.mark.parametrize("bound", ["REVIEW_STORE_MAX", "REVIEW_STORE_MAX_BYTES"])
def test_a_full_store_refuses_a_start_and_a_rerun_and_still_ends_what_it_took(path, store, monkeypatch, bound):
    """The last attempt that fits ends as large as one can, is saved and is checked, all in a store with no room."""
    done = finished(store)
    used = (
        STATUS_ROOM_BYTES
        + 2 * SAVE_ROOM_BYTES
        + len(json.dumps(AUDITS["unsaved"]["report"], separators=(",", ":"), ensure_ascii=False).encode())
    )
    monkeypatch.setattr(review_store, bound, 2 if bound == "REVIEW_STORE_MAX" else used + AUDIT_ROOM_BYTES)
    audit = running(store, turn="last")
    before = everything(path)
    for write in (lambda: start(store, turn="one too many"), lambda: store.rerun(done, model="opus")):
        with pytest.raises(ReviewRefused) as refused:
            write()
        assert (refused.value.status, refused.value.reply()["code"]) == (507, "full")
    assert everything(path) == before, "nothing stored, nothing evicted"
    assert store.reserve(TARGET, label="rs-dev-a", model="opus").review.id == done, "a report that is there is still the answer"

    end = largest_end()
    end = ReportEnd({**end.report, "target": {**TARGET, "turn": "last"}}, end.counts, end.usage)
    assert store.finish(audit, end).changed
    for n in range(REVIEW_CONCERNS_MAX):
        assert store.mark_saved(audit, f"concern-{n + 1}", finding="f-000000000001", rev=n + 1).changed
    assert store.mark_freshness(audit, {"state": "unknown", "checked_at": NOW}).changed
    with pytest.raises(ReviewRefused):
        start(store, turn="one too many")


def test_an_attempt_gives_back_the_room_it_did_not_use(store, monkeypatch):
    monkeypatch.setattr(review_store, "REVIEW_STORE_MAX_BYTES", AUDIT_ROOM_BYTES + STATUS_ROOM_BYTES)
    first = start(store)
    with pytest.raises(ReviewRefused):
        start(store, turn="other")
    store.cancel(first.id)
    assert start(store, turn="other").attempt == 1


def test_the_largest_audit_fits_the_room_it_was_given(path):
    """Every part of a status at its longest, in the characters that take the most bytes."""
    stamp, large = "x" * 128, 9007199254740991
    store = ReviewStore(RackDb(path), clock=Clock(1_797_000_000.1234567))
    target = {**TARGET, "conversation": stamp, "turn": stamp, "scope": "artifact", "revision": "sha256:" + "a" * 64}
    audit = store.reserve(target, label="\x01" * 200, model="sonnet").review.id
    store.pin(audit, DIGEST)
    store.send(audit)
    plan = {"five_hour": 1.0000000000000002, "seven_day": 1.0000000000000002}
    used = dict.fromkeys(("input_tokens", "output_tokens", "turns", "duration_ms"), large)
    usage = {"model": "claude-" + "x" * 63, **used, "list_usd": 0.30000000000000004, "plan": plan}
    store.finish(audit, NoReportEnd("client_error", usage))
    freshness = {"state": "stale", "checked_at": 1_797_000_001.1234567, "moved": "revision", "now": "sha256:" + "b" * 64}
    status = store.mark_freshness(audit, freshness).review.wire()
    counts = dict.fromkeys(AUDITS["unsaved"]["review"]["counts"], 100)
    size = len(
        json.dumps(
            {**status, "counts": counts, "seq": large, "attempt": large, "rerun_of": MISSING}, separators=(",", ":")
        ).encode()
    )
    assert size <= STATUS_ROOM_BYTES
    save = {"concern": "concern-40", "state": "saved", "finding": "f-000000000001", "rev": 500}
    assert len(json.dumps(save, separators=(",", ":")).encode()) < SAVE_ROOM_BYTES


# ── What the store refuses to hold ────────────────────────────────────────────────────────────────────────────


def with_evidence(**changes) -> dict:
    report = AUDITS["unsaved"]["report"]
    first, *rest = report["evidence"]
    return {**report, "evidence": [{**first, **changes}, *rest]}


@pytest.mark.parametrize(
    "make",
    [
        lambda: ending(report={**AUDITS["unsaved"]["report"], "transcript": "every word"}),
        lambda: ending(report=with_evidence(text="the whole file")),
        lambda: ending(report=with_evidence(excerpt="x" * 4097)),
        lambda: ending(
            report={**AUDITS["unsaved"]["report"], "tasks": [{"id": "a", "text": "x" * REVIEW_REPORT_MAX_BYTES, "source": "e1"}]}
        ),
        lambda: ending(report={**AUDITS["unsaved"]["report"], "concerns": AUDITS["unsaved"]["report"]["concerns"] * 14}),
        lambda: ending(counts=AUDITS["clean"]["review"]["counts"]),
        lambda: ending(usage=None),
        lambda: ending(usage={**USAGE, "stdout": "x" * 1024}),
        lambda: NoReportEnd("tired"),
        lambda: NoReportEnd("missing_proof"),
    ],
    ids=[
        "a transcript",
        "a packet's text",
        "an excerpt too long",
        "a report too large",
        "too many concerns",
        "other counts",
        "no usage",
    ]
    + ["output beside the usage", "an unknown reason", "missing proof without a report"],
)
def test_an_end_that_breaks_the_contract_is_never_made(make):
    with pytest.raises(ValueError):
        make()


def test_a_write_out_of_order_or_out_of_shape_stores_nothing(path, store):
    fresh, sent, done = start(store, turn="fresh").id, running(store, turn="sent"), finished(store)
    pinned = start(store, turn="pinned").id
    store.pin(pinned, DIGEST)
    before = everything(path)
    for write in (
        lambda: start(store, turn="x" * 129),
        lambda: store.reserve({**TARGET, "path": "/"}, label="a", model="opus"),
        lambda: store.reserve(TARGET, label="", model="opus"),
        lambda: store.reserve(TARGET, label="a", model="another"),
        lambda: store.rerun(done, model="another"),
        lambda: store.pin(fresh, "sha256:short"),
        lambda: store.pin(pinned, DIGEST),
        lambda: store.send(fresh),
        lambda: store.finish(pinned, ending()),
        lambda: store.finish(pinned, NoReportEnd("timeout")),
        lambda: store.finish(pinned, NoReportEnd("cancelled", USAGE)),
        lambda: store.finish(sent, NoReportEnd("canary_failed")),
        lambda: store.finish(sent, ending()),
        lambda: store.mark_freshness(done, {"state": "clean", "checked_at": NOW}),
        lambda: store.mark_freshness(done, {"state": "unknown", "checked_at": NOW, "why": "x" * 256}),
        lambda: store.mark_unsaved(done, "concern-3", "off"),
        lambda: store.mark_unsaved(done, "concern-1", "tired"),
        lambda: store.mark_saved(done, "concern-1", finding="x", rev=1),
        lambda: store.mark_saved(done, "concern-1", finding="f-000000000001", rev=True),
        lambda: store.history(limit=101),
    ):
        with pytest.raises(ValueError):
            write()
        assert everything(path) == before


def test_a_refusal_has_a_code_of_the_wire_and_quotes_nothing():
    with pytest.raises(ValueError):
        ReviewRefused("off", "x")
    assert ReviewRefused("full", "f").reply() == {"ok": False, "code": "full", "error": "f"}


# ── The database itself, and the migration ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM review_audits",
        "DELETE FROM review_reports",
        "UPDATE review_reports SET report = '{}'",
        "UPDATE review_audits SET revision = 'x'",
        "UPDATE review_audits SET evidence_digest = 'x'",
        "UPDATE review_audits SET state = 'running', ended_at = NULL",
        "UPDATE review_audits SET usage = NULL",
    ],
)
def test_the_database_itself_keeps_an_audit_that_is_over(path, store, statement):
    finished(store)
    before = everything(path)
    with pytest.raises(sqlite3.IntegrityError, match="never"), RackDb(path).write() as conn:
        conn.execute(statement)
    assert everything(path) == before


def test_the_database_itself_allows_one_active_attempt_at_a_target(path, store):
    audit = running(store)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"), RackDb(path).write() as conn:
        conn.execute(
            "INSERT INTO review_audits (id, lineage, conversation, turn, scope, revision, label, attempt, rerun_of, model,"
            " requested_at, state, freshness, saves, bytes)"
            " SELECT 'audit-second', lineage, conversation, turn, scope, revision, label, 2, id, model,"
            " requested_at, 'reserved', freshness, saves, bytes FROM review_audits WHERE id = ?",
            (audit,),
        )


def test_a_rack_db_from_before_the_store_is_migrated_in_place_and_reopens(path):
    (before,) = [n for n, rung in enumerate(rack_db.MIGRATIONS) if "CREATE TABLE review_audits " in rung]
    conn = sqlite3.connect(path, isolation_level=None)
    for step, script in enumerate(rack_db.MIGRATIONS[:before]):
        conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {step + 1};\nCOMMIT;")
    conn.execute(
        "INSERT INTO findings (seq, id, state, rev, repeats, source_lineage, created_at, updated_at, made)"
        " VALUES (1, 'f-000000000001', 'open', 1, 0, ?, 7, 7, '{}')",
        (TARGET["lineage"],),
    )
    conn.close()

    upgraded = store_at(path)
    assert upgraded.history().wire() == {"reviews": [], "next_before": None}
    audit = finished(upgraded)
    with RackDb(path).read() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == rack_db.SCHEMA_VERSION
        assert conn.execute("SELECT id, state, updated_at FROM findings").fetchone()[:] == ("f-000000000001", "open", 7)
    assert store_at(path).detail(audit).report == AUDITS["unsaved"]["report"]


def test_the_states_are_the_databases():
    (rung,) = [rung for rung in rack_db.MIGRATIONS if "CREATE TABLE review_audits " in rung]
    assert f"state IN {REVIEW_STATES}" in rung


def test_a_pull_requests_link_is_kept_with_the_digest_and_set_once(store):
    link = "https://github.com/sample-org/recipe-box/pull/12"
    target = {**TARGET, "scope": "pull_request", "turn": "pr-12", "revision": "ab" * 20}
    audit = store.reserve(target, label="rs-dev-a", model="opus").review.id
    assert store.pull_of(audit) is None
    store.pin(audit, DIGEST, pull=link)
    assert store.pull_of(audit) == link and "pull" not in store.status(audit).wire()
    with pytest.raises(sqlite3.IntegrityError), store.db.write() as conn:
        conn.execute("UPDATE review_audits SET pull = ? WHERE id = ?", (link + "3", audit))
