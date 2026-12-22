"""Findings' store (findings.py): the wire's exchange replayed step for step, one finding per retry, one winner per
contested revision, evidence and decisions that outlive a restart and the note they came from, caps that refuse and
never evict, and a rack.sqlite from before the store that migrates in place."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from itertools import count
from pathlib import Path

import pytest
from test_shared_memory import Clock, HeldDb

from tldrack import findings, rack_db
from tldrack.findings import (
    FINDING_STATES,
    FindingDecision,
    FindingDetailRead,
    FindingEvidence,
    FindingLink,
    FindingObserver,
    FindingPageRead,
    FindingProducer,
    FindingPromotion,
    FindingReceipt,
    FindingRefused,
    FindingStore,
    FindingSubmission,
    action_request,
    counts_request,
    finding_next_state,
    finding_note_description,
    read_request,
    submission_request,
)
from tldrack.rack_db import RackDb
from tldrack.shared_memory import MemoryAuthor, MemoryRefused, MemoryScope, MemoryStore, write_request

LINEAGE_A = "a0a0a0a0-0000-4000-8000-00000000000a"
LINEAGE_B = "b0b0b0b0-0000-4000-8000-00000000000b"
RACK = MemoryScope.rack()
NOTE = "observations/20261221T100000Z-0a0a0a0a"
MISSING = "f-ffffffffffff"
EXCHANGE = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/findings-exchange.json").read_text(encoding="utf-8")
)


def agent(lineage: str, name: str) -> FindingProducer:
    return FindingProducer(FindingObserver("agent", lineage, name), lineage, name)


A, B = agent(LINEAGE_A, "rs-dev-a"), agent(LINEAGE_B, "rs-dev-b")


def report(submission_id: str = "sub-label-01", **changes) -> FindingSubmission:
    said = {"description": "Renaming a board drops its label", "impact": "An empty row", "next_check": "Rename one"}
    evidence = (FindingEvidence("The field was empty after a reload"),)
    return FindingSubmission(**{"submission_id": submission_id, "evidence": evidence, **said, **changes})


def store_at(path: Path, db: RackDb | None = None, prefix: str = "0") -> FindingStore:
    """A store on its own RackDb: its own lock and its own connections, as another process has."""
    ids = count(1)
    return FindingStore(db or RackDb(path), clock=Clock(), new_id=lambda: f"f-{prefix}{next(ids):011d}")


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "rack.sqlite"


@pytest.fixture
def store(path: Path) -> FindingStore:
    return store_at(path)


def refusal(call, *args) -> FindingRefused:
    with pytest.raises(FindingRefused) as refused:
        call(*args)
    return refused.value


def everything(path: Path) -> list[tuple]:
    """Every stored row of both tables: what "nothing was stored" is checked against."""
    with RackDb(path).read() as conn:
        rows = conn.execute("SELECT * FROM findings").fetchall() + conn.execute("SELECT * FROM finding_entries").fetchall()
    return [tuple(row) for row in rows]


# ── The wire's exchange, replayed against the store ───────────────────────────────────────────────────────────


def producer_of(wire: dict) -> FindingProducer:
    observer, place = wire["observer"], wire["place"]
    run = place["run"] or {"id": None, "step": None}
    return FindingProducer(
        FindingObserver(observer["kind"], observer.get("lineage") or observer["audit_id"], observer["name"]),
        source_lineage=place["source"]["lineage"],
        source_label=place["source"]["label"],
        run_id=run["id"],
        run_step=run["step"],
        turn=place["turn"],
        revision=place["revision"],
    )


def act(store: FindingStore, body: object) -> dict:
    action = action_request(body)
    if isinstance(action, FindingPromotion):
        finding = store.promote(action)
    else:
        finding = store.link(action) if isinstance(action, FindingLink) else store.transition(action)
    return {"ok": True, "finding": finding.wire()}


def answer(store: FindingStore, memory: MemoryStore, step: dict) -> tuple[int, dict]:
    try:
        if "submit" in step:
            producer = producer_of(EXCHANGE["producers"][step["as"]])
            return 200, store.capture(submission_request(step["submit"]), producer).wire()
        if "act" in step:
            return 200, act(store, step["act"])
        if "count" in step:
            return 200, store.counts(counts_request(step["count"]))
        if "read" in step:
            read = read_request(step["read"])
            return 200, (store.detail(read) if isinstance(read, FindingDetailRead) else store.page(read)).wire()
        write = write_request(step["memory"])
        if write.op == "rm":
            removed = memory.rm(RACK, write.key, if_rev=write.if_rev)
            return 200, {"ok": True, "scope": "rack", "key": write.key, "removed_rev": removed}
        observer = EXCHANGE["producers"][step["as"]]["observer"]
        author = MemoryAuthor(observer["lineage"], observer["name"])
        record = memory.set(RACK, write.key, if_rev=write.if_rev, value=write.value, author=author)
        return 200, {"ok": True, "record": record.wire()}
    except FindingRefused as refused:
        return refused.status, refused.reply()


@pytest.mark.parametrize("reopened", [False, True], ids=["one bridge", "a restart before every step"])
def test_the_wire_exchange_replays_against_the_store(path, reopened):
    """Every status and every reply, field for field, but for a refusal's wording."""
    ids = count(1)
    clock = Clock()

    def opened() -> tuple[FindingStore, MemoryStore]:
        db = RackDb(path)
        return FindingStore(db, clock=clock, new_id=lambda: f"f-{next(ids):012d}"), MemoryStore(db, clock=clock)

    store, memory = opened()
    for step in EXCHANGE["steps"]:
        if reopened:
            store, memory = opened()
        clock.now = step["at"]
        status, reply = answer(store, memory, step)
        error = reply.pop("error", None)
        expected = {name: value for name, value in step["reply"].items() if name != "error"}
        assert (status, reply) == (step["status"], expected), step["note"]
        assert (error is None) == (status == 200), step["note"]
        assert len(error or "") <= findings.FINDING_ERROR_MAX


@pytest.mark.parametrize("invalid", EXCHANGE["invalid"], ids=lambda invalid: invalid["why"])
def test_every_invalid_request_of_the_wire_is_refused(invalid):
    call, body = (submission_request, invalid["submit"]) if "submit" in invalid else (action_request, invalid["act"])
    assert refusal(call, body).code == "invalid"


@pytest.mark.parametrize("cut", EXCHANGE["descriptions"], ids=lambda cut: f"{ord(cut['unit'][0]):x} x {cut['times']}")
def test_a_note_is_cut_to_whole_characters_as_the_wire_says(cut):
    assert finding_note_description(cut["unit"] * cut["times"]) == cut["unit"] * cut["keeps"]


def test_what_is_not_a_note_has_no_description():
    assert finding_note_description("\n  two\nlines ") == "two\nlines "
    for value in ("", " \n", "a\udc00", 3, None, ["a"], {"text": "a"}):
        assert finding_note_description(value) is None


# ── One retry, one finding ────────────────────────────────────────────────────────────────────────────────────


def race(path: Path, first, second) -> tuple[object, object]:
    """`first(db)` stops just before its COMMIT; `second(db)` starts meanwhile on an independent RackDb and must wait."""
    held, results = HeldDb(path), {}

    def run(name, call, db):
        try:
            results[name] = call(db)
        except (FindingRefused, MemoryRefused) as refused:
            results[name] = refused

    one = threading.Thread(target=run, args=("one", first, held))
    one.start()
    assert held.inside.wait(10)
    two = threading.Thread(target=run, args=("two", second, RackDb(path)))
    two.start()
    two.join(0.3)
    assert two.is_alive(), "the second writer waits for the first one's transaction"
    held.release.set()
    one.join(10)
    two.join(10)
    return results["one"], results["two"]


def test_two_sends_of_one_submission_at_once_make_one_finding(path):
    first, second = race(
        path,
        lambda db: store_at(path, db).capture(report(), A),
        lambda db: store_at(path, db, "b").capture(report(), A),
    )
    assert first == FindingReceipt("f-000000000001", 1, replayed=False)
    assert second == FindingReceipt("f-000000000001", 1, replayed=True)
    assert store_at(path).counts()["open"] == 1


def test_two_reports_made_at_once_are_both_kept(path):
    first, second = race(
        path,
        lambda db: store_at(path, db).capture(report(), A),
        lambda db: store_at(path, db, "b").capture(report(), B),
    )
    assert not first.replayed and not second.replayed
    page = store_at(path).page(FindingPageRead())
    assert [(finding.seq, finding.id) for finding in page.findings] == [(2, second.id), (1, first.id)]


def test_a_reused_name_is_another_producer(store):
    """The session closed, and a new one took its name: its retry ids, its counts and its findings are its own."""
    again = agent(LINEAGE_B, "rs-dev-a")
    first, second = store.capture(report(), A), store.capture(report(impact="Another bug"), again)
    assert first.id != second.id and not second.replayed
    assert [store.counts(lineage)["open"] for lineage in (LINEAGE_A, LINEAGE_B)] == [1, 1]
    (own,) = store.page(FindingPageRead(lineage=LINEAGE_B)).findings
    assert own.id == second.id and own.wire()["author"] == {"kind": "agent", "lineage": LINEAGE_B, "name": "rs-dev-a"}


def test_an_audit_whose_id_is_a_lineage_is_still_another_producer(store):
    audit = FindingProducer(FindingObserver("reviewer", LINEAGE_A, "review"), LINEAGE_A, "rs-dev-a", revision="c" * 40)
    assert store.capture(report(), A).id != store.capture(report(), audit).id


def test_an_id_already_given_is_never_given_again(path):
    ids = iter(["f-00000000000a", "f-00000000000a", "f-00000000000b"])
    store = FindingStore(RackDb(path), new_id=lambda: next(ids))
    assert [store.capture(report(f"sub-label-0{n}"), A).id for n in (1, 2)] == ["f-00000000000a", "f-00000000000b"]


def test_an_id_the_store_makes_is_the_wires(path):
    assert findings.FINDING_ID_RE.fullmatch(FindingStore(RackDb(path)).capture(report(), A).id)


def test_independent_repeats_each_keep_their_observer(store):
    first = store.capture(report(), A).id
    for n in range(3):
        lineage = f"{n}0000000-0000-4000-8000-000000000000"
        seen = agent(lineage, f"rs-dev-{n}")
        assert store.capture(report(repeats=first, impact=f"seen by {n}"), seen).rev == n + 2
    detail = store.detail(FindingDetailRead(first))
    assert detail.finding.repeats == 3 and detail.finding.state == "open"
    assert [(entry["actor"]["name"], entry["impact"]) for entry in detail.history[:3]] == [
        (f"rs-dev-{n}", f"seen by {n}") for n in (2, 1, 0)
    ]
    assert detail.finding.wire()["author"]["name"] == "rs-dev-a", "a repeat does not change who found it first"


# ── Promotion copies the note ─────────────────────────────────────────────────────────────────────────────────


def note(path: Path, text: object = "the list flickers", if_rev: int = 0) -> MemoryStore:
    memory = MemoryStore(RackDb(path), clock=Clock())
    memory.set(RACK, NOTE, if_rev=if_rev, value=text, author=MemoryAuthor(LINEAGE_A, "rs-dev-a"))
    return memory


def test_a_promoted_note_survives_its_edit_and_its_removal(path, store):
    memory = note(path)
    made = store.promote(FindingPromotion(NOTE, 1)).wire()
    memory.set(RACK, NOTE, if_rev=1, value="never mind", author=MemoryAuthor(LINEAGE_B, "rs-dev-b"))
    memory.rm(RACK, NOTE, if_rev=2)
    kept = store_at(path)
    assert kept.promote(FindingPromotion(NOTE, 1)).wire() == made, "sent again: the same finding"
    assert kept.page(FindingPageRead()).wire()["findings"] == [made]
    assert made["note"]["text"] == "the list flickers" and made["author"]["lineage"] == LINEAGE_A
    assert [entry["actor"] for entry in kept.detail(FindingDetailRead(made["id"])).history] == [{"kind": "operator"}]


def test_a_removal_that_commits_first_leaves_nothing_to_promote(path):
    note(path)
    removed, refused = race(
        path,
        lambda db: MemoryStore(db).rm(RACK, NOTE, if_rev=1),
        lambda db: store_at(path, db).promote(FindingPromotion(NOTE, 1)),
    )
    assert removed == 1
    assert refused.code == "stale_note" and refused.reply()["current"] is None
    assert everything(path) == []


def test_a_promotion_that_commits_first_outlives_the_removal(path):
    note(path)
    made, removed = race(
        path,
        lambda db: store_at(path, db).promote(FindingPromotion(NOTE, 1)),
        lambda db: MemoryStore(db).rm(RACK, NOTE, if_rev=1),
    )
    assert removed == 1 and MemoryStore(RackDb(path)).get(RACK, NOTE) is None
    assert store_at(path).page(FindingPageRead()).findings == (made,)


@pytest.mark.parametrize(
    "scope, key",
    [("session", NOTE), ("run", NOTE), ("rack", "notes/a"), ("rack", "observations"), ("rack", "observations/"), ("rack", 7)],
)
def test_a_private_or_other_key_is_never_promoted(scope, key):
    assert refusal(action_request, {"action": "promote", "scope": scope, "key": key, "rev": 1}).code == "invalid"


def test_a_private_note_under_the_same_key_is_not_the_racks(path, store):
    memory = MemoryStore(RackDb(path))
    for scope in (MemoryScope.session(LINEAGE_A), MemoryScope.run("R1221-0a0a")):
        memory.set(scope, NOTE, if_rev=0, value="private", author=MemoryAuthor(LINEAGE_A, "rs-dev-a"))
    refused = refusal(store.promote, FindingPromotion(NOTE, 1))
    assert refused.code == "stale_note" and refused.more == {"current": None}


# ── One winner per contested revision ─────────────────────────────────────────────────────────────────────────


def test_two_decisions_at_one_rev_have_one_winner(path, store):
    made = store.capture(report(), A).id
    won, lost = race(
        path,
        lambda db: store_at(path, db).transition(FindingDecision("resolve", made, 1, "Fixed")),
        lambda db: store_at(path, db).transition(FindingDecision("dismiss", made, 1, "Expected")),
    )
    assert (won.state, won.rev) == ("resolved", 2)
    assert lost.code == "stale_rev" and lost.status == 409 and lost.reply()["current"] == won.wire()
    history = store.detail(FindingDetailRead(made)).history
    assert [entry.get("reason") for entry in history] == ["Fixed", None]


def test_a_stale_writer_cannot_undo_a_reopen(path, store):
    made = store.capture(report(), A).id
    store.transition(FindingDecision("resolve", made, 1, "Fixed"))
    reopened = store.transition(FindingDecision("reopen", made, 2, "Still there"))
    before = everything(path)
    for if_rev in (1, 2):
        for stale in (FindingDecision("resolve", made, if_rev, "Fixed"), FindingDecision("dismiss", made, if_rev, "No")):
            assert refusal(store.transition, stale).reply()["current"] == reopened.wire()
        assert refusal(store.link, FindingLink(made, if_rev, "fix", "a" * 40)).code == "stale_rev"
    assert everything(path) == before and store.counts()["open"] == 1


def test_a_repeat_makes_an_earlier_read_stale(store):
    made = store.capture(report(), A).id
    store.capture(report(repeats=made), B)
    refused = refusal(store.transition, FindingDecision("dismiss", made, 1, "Seen once"))
    assert refused.more["current"]["repeats"] == 1


def test_the_transitions_are_the_tables():
    allowed = {(s, d): finding_next_state(s, d) for s in FINDING_STATES for d in findings.FINDING_DECISIONS}
    assert {pair: state for pair, state in allowed.items() if state is not None} == {
        ("open", "defer"): "deferred",
        ("open", "resolve"): "resolved",
        ("open", "dismiss"): "dismissed",
        ("deferred", "resolve"): "resolved",
        ("deferred", "dismiss"): "dismissed",
        ("deferred", "reopen"): "open",
        ("resolved", "reopen"): "open",
        ("dismissed", "reopen"): "open",
    }


def test_a_link_to_a_finding_that_is_not_there_is_refused(path, store):
    made = store.capture(report(), A).id
    before = everything(path)
    assert refusal(store.link, FindingLink(made, 1, "repeat", MISSING)).code == "unknown_finding"
    assert everything(path) == before


# ── Nothing partial, nothing removed ──────────────────────────────────────────────────────────────────────────


class CutDb(RackDb):
    """A RackDb whose write fails after its body ran and before COMMIT: a full disk, a killed process."""

    @contextmanager
    def write(self):
        with super().write() as conn:
            yield conn
            raise OSError("no space left")


def test_a_write_that_fails_leaves_no_partial_history(path, store):
    note(path)
    made = store.capture(report(), A).id
    before, cut = everything(path), store_at(path, CutDb(path), "c")
    for write in (
        lambda: cut.capture(report("sub-label-02"), A),
        lambda: cut.capture(report("sub-label-03", repeats=made), B),
        lambda: cut.promote(FindingPromotion(NOTE, 1)),
        lambda: cut.link(FindingLink(made, 1, "fix", "a" * 40)),
        lambda: cut.transition(FindingDecision("resolve", made, 1, "Fixed")),
    ):
        with pytest.raises(OSError, match="no space left"):
            write()
        assert everything(path) == before
    assert store.capture(report("sub-label-02"), A).replayed is False, "the retry after it lands, once"


def test_an_entry_that_cannot_be_written_takes_the_finding_with_it(path, store):
    """The history row fails after the finding's own row went in."""
    with RackDb(path).write() as conn:
        conn.execute("CREATE TRIGGER cut BEFORE INSERT ON finding_entries BEGIN SELECT RAISE(ABORT, 'cut'); END")
    with pytest.raises(sqlite3.IntegrityError, match="cut"):
        store.capture(report(), A)
    assert everything(path) == []


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM findings",
        "DELETE FROM finding_entries",
        "UPDATE finding_entries SET entry = '{}'",
        "UPDATE findings SET made = '{}'",
        "UPDATE findings SET source_lineage = 'x'",
    ],
)
def test_the_database_itself_keeps_what_was_reported_and_decided(path, store, statement):
    store.capture(report(), A)
    before = everything(path)
    with pytest.raises(sqlite3.IntegrityError, match="never"), RackDb(path).write() as conn:
        conn.execute(statement)
    assert everything(path) == before


def test_a_memory_write_never_reaches_a_finding(path, store):
    memory = note(path)
    made = store.promote(FindingPromotion(NOTE, 1))
    before = everything(path)
    author = MemoryAuthor(LINEAGE_B, "rs-dev-b")
    for key in (made.id, "findings", f"findings/{made.id}", "observations/x"):
        memory.set(RACK, key, if_rev=0, value={"state": "resolved", "id": made.id}, author=author)
    memory.rm(RACK, NOTE, if_rev=1)
    assert everything(path) == before


# ── Reads ─────────────────────────────────────────────────────────────────────────────────────────────────────


def test_pages_under_writes_skip_nothing_and_repeat_nothing(store):
    made = [store.capture(report(f"sub-page-{n:02d}"), A).id for n in range(7)]
    seen, before = [], None
    for turn in range(10):
        page = store.page(FindingPageRead(limit=2, before=before))
        seen += [finding.id for finding in page.findings]
        before = page.next_before
        if before is None:
            break
        store.capture(report(f"sub-late-{turn:02d}"), B)
        oldest = store.detail(FindingDetailRead(made[turn])).finding
        store.transition(FindingDecision("defer", oldest.id, oldest.rev, "Later"))
        store.capture(report(f"sub-again-{turn:02d}", repeats=made[-1]), B)
    assert seen == made[::-1]


def test_a_page_that_ends_exactly_has_no_cursor(store):
    for n in range(2):
        store.capture(report(f"sub-page-{n:02d}"), A)
    page = store.page(FindingPageRead(limit=2))
    assert len(page.findings) == 2 and page.next_before is None
    assert store.page(FindingPageRead(state="resolved")).wire() == {"findings": [], "next_before": None}
    assert [f.seq for f in store.page(FindingPageRead(state="open", lineage=LINEAGE_A, before=2)).findings] == [1]


def test_a_long_history_reads_in_pages(store):
    made = store.capture(report(), A).id
    for rev in range(1, 60):
        store.transition(FindingDecision("defer" if rev % 2 else "reopen", made, rev, f"reason {rev}"))
    newest = store.detail(FindingDetailRead(made))
    assert [entry["rev"] for entry in newest.history] == list(range(60, 10, -1)) and newest.next_before == 11
    rest = store.detail(FindingDetailRead(made, before=newest.next_before))
    assert [entry["rev"] for entry in rest.history] == list(range(10, 0, -1)) and rest.next_before is None
    assert rest.history[-1]["kind"] == "captured"


def test_counts_read_no_text(path, store):
    """The SQLite authorizer sees every column a statement reads: none of them holds what anyone wrote."""
    store.capture(report(), A)
    read: set[tuple[str, str]] = set()

    class Watched(RackDb):
        def _open(self):
            conn = super()._open()

            def allow(action, table, column, *_):
                if action == sqlite3.SQLITE_READ:
                    read.add((table, column))
                return sqlite3.SQLITE_OK

            conn.set_authorizer(allow)
            return conn

    watched = FindingStore(Watched(path))
    read.clear()
    assert watched.counts() == {"open": 1, "deferred": 0, "resolved": 0, "dismissed": 0}
    assert watched.counts(LINEAGE_B)["open"] == 0
    columns = {column for table, column in read if table == "findings" and column}
    assert columns == {"state", "source_lineage"} and not any(table == "finding_entries" for table, _ in read)


@pytest.mark.parametrize(
    "query",
    ["id=f-1", f"id={MISSING}&limit=5", f"id={MISSING}&before=0", "state=closed", "state=open&state=deferred", "lineage=rs-dev-a"]
    + ["limit=0", "limit=101", "limit=", "before=0", "before=1e2", "text=label", "&".join(f"p{n}=1" for n in range(9))],
)
def test_a_bad_read_is_invalid(query):
    assert refusal(read_request, query).code == "invalid"


def test_a_read_is_a_page_or_one_finding():
    assert read_request("") == FindingPageRead(None, None, findings.FINDINGS_PAGE_DEFAULT, None)
    assert read_request(f"state=open&lineage={LINEAGE_A}&limit=5&before=9") == FindingPageRead("open", LINEAGE_A, 5, 9)
    assert read_request(f"id={MISSING}&before=3") == FindingDetailRead(MISSING, 3)
    assert counts_request("") is None and counts_request(f"lineage={LINEAGE_A}") == LINEAGE_A
    for query in ("state=open", "lineage=", "limit=5"):
        assert refusal(counts_request, query).code == "invalid"


# ── Caps refuse, and never evict ──────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("cap", ["FINDING_STORE_MAX", "FINDING_PRODUCER_MAX"])
def test_a_full_store_refuses_a_new_finding_and_keeps_every_one(path, store, monkeypatch, cap):
    note(path)
    monkeypatch.setattr(findings, cap, 2)
    made = [store.capture(report(f"sub-label-0{n}"), A) for n in (1, 2)]
    before = everything(path)
    refused = refusal(store.capture, report("sub-label-03"), A)
    assert refused.code == "full" and refused.status == 507 and everything(path) == before
    assert store.capture(report("sub-label-01"), A) == FindingReceipt(made[0].id, 1, replayed=True), "a retry still answers"
    assert store.transition(FindingDecision("defer", made[0].id, 1, "Later")).state == "deferred", "a decision needs no new row"
    if cap == "FINDING_STORE_MAX":
        assert refusal(store.promote, FindingPromotion(NOTE, 1)).code == "full"
    else:
        assert store.capture(report("sub-label-03"), B).rev == 1, "another producer has its own room"


def test_a_finding_that_holds_every_repeat_still_takes_a_decision(store, monkeypatch):
    monkeypatch.setattr(findings, "FINDING_REPEATS_MAX", 1)
    made = store.capture(report(), A).id
    store.capture(report("sub-again-01", repeats=made), B)
    assert refusal(store.capture, report("sub-again-02", repeats=made), B).code == "full"
    assert store.transition(FindingDecision("resolve", made, 2, "Fixed")).rev == 3


def test_a_full_history_refuses_a_decision_and_keeps_the_last_one(path, store, monkeypatch):
    monkeypatch.setattr(findings, "FINDING_HISTORY_MAX", 2)
    made = store.capture(report(), A).id
    store.transition(FindingDecision("defer", made, 1, "Later"))
    before = everything(path)
    assert refusal(store.transition, FindingDecision("reopen", made, 2, "Now")).code == "full"
    assert everything(path) == before


def test_the_store_counts_the_bytes_of_findings_and_their_history(path, store, monkeypatch):
    made = store.capture(report(), A).id
    with RackDb(path).read() as conn:
        row = conn.execute("SELECT made, entry, bytes FROM findings JOIN finding_entries ON finding = seq").fetchone()
    held = len(row["made"].encode()) + len(row["entry"].encode())
    assert row["bytes"] == held
    decision = FindingDecision("defer", made, 1, "é" * 20)
    entry = {"kind": "decided", "actor": {"kind": "operator"}, "decision": "defer", "from": "open", "to": "deferred"}
    size = len(json.dumps({**entry, "reason": decision.reason}, separators=(",", ":"), ensure_ascii=False).encode())
    monkeypatch.setattr(findings, "FINDING_STORE_MAX_BYTES", held + size - 1)
    before = everything(path)
    assert refusal(store.transition, decision).code == "full" and everything(path) == before
    monkeypatch.setattr(findings, "FINDING_STORE_MAX_BYTES", held + size)
    assert store.transition(decision).rev == 2


def test_a_store_full_of_reports_still_takes_the_operators_decisions(path, store, monkeypatch):
    """The reserve is at its real size; the whole is lowered to what the store holds plus the reserve."""
    note(path)
    made, other = (store.capture(report(f"sub-label-0{n}"), A).id for n in (1, 2))
    with RackDb(path).read() as conn:
        held = conn.execute("SELECT SUM(bytes) FROM finding_entries").fetchone()[0]
    monkeypatch.setattr(findings, "FINDING_STORE_MAX_BYTES", held + findings.FINDING_STORE_DECISION_BYTES)
    before = everything(path)

    def reports_are_refused():
        for write, *args in (
            (store.capture, report("sub-label-03"), A),
            (store.capture, report("sub-label-04", repeats=made), B),
            (store.promote, FindingPromotion(NOTE, 1)),
        ):
            assert refusal(write, *args).code == "full"

    reports_are_refused()
    assert everything(path) == before
    assert store.capture(report("sub-label-01"), A).replayed, "a retry still answers"
    assert store.transition(FindingDecision("resolve", made, 1, "Fixed")).state == "resolved"
    assert store.transition(FindingDecision("reopen", made, 2, "Still there")).state == "open"
    assert store.link(FindingLink(made, 3, "repeat", other)).rev == 4
    reports_are_refused()
    assert store_at(path).detail(FindingDetailRead(made)).finding.rev == 4


def test_a_report_may_fill_the_store_up_to_the_reserve(path, store, monkeypatch):
    store.capture(report("sub-label-01"), A)
    with RackDb(path).read() as conn:
        size = conn.execute("SELECT SUM(bytes) FROM finding_entries").fetchone()[0]
    whole = 2 * size + findings.FINDING_STORE_DECISION_BYTES
    monkeypatch.setattr(findings, "FINDING_STORE_MAX_BYTES", whole - 1)
    assert refusal(store.capture, report("sub-label-02"), A).code == "full"
    monkeypatch.setattr(findings, "FINDING_STORE_MAX_BYTES", whole)
    assert store.capture(report("sub-label-02"), A).rev == 1


# ── What the bridge stamps, and what a request carries ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "make",
    [
        lambda: FindingObserver("operator", LINEAGE_A, "x"),
        lambda: FindingObserver("agent", "rs-dev-a", "x"),
        lambda: FindingObserver("reviewer", "an audit", "x"),
        lambda: FindingObserver("agent", LINEAGE_A, ""),
        lambda: FindingProducer(A.observer, "rs-dev-a", "x"),
        lambda: FindingProducer(A.observer, LINEAGE_A, ""),
        lambda: FindingProducer(A.observer, LINEAGE_B, "rs-dev-b"),
        lambda: FindingProducer(A.observer, LINEAGE_A, "x", run_id="R" * 41),
        lambda: FindingProducer(A.observer, LINEAGE_A, "x", run_step="S1"),
        lambda: FindingProducer(A.observer, LINEAGE_A, "x", turn="a turn"),
        lambda: FindingProducer(A.observer, LINEAGE_A, "x", revision="main"),
        lambda: FindingProducer(FindingObserver("reviewer", "audit-1", "review"), LINEAGE_A, "x"),
    ],
)
def test_a_producer_the_bridge_did_not_prove_writes_nothing(make):
    assert refusal(make).code == "no_writer"


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {**json.loads(report().canonical()), "repeats": None},
        {**json.loads(report().canonical()), "repeats": "f-1"},
        {**json.loads(report().canonical()), "evidence": {"text": "e"}},
        {**json.loads(report().canonical()), "evidence": [{"text": "e", "link": None}]},
        {**json.loads(report().canonical()), "evidence": [{"text": "e", "link": "http://example.com"}]},
        {**json.loads(report().canonical()), "evidence": [{"text": "x" * 4096}] * 4},
        {**json.loads(report().canonical()), "description": "x" * 4097},
        {**json.loads(report().canonical()), "description": "é" * 2049},
        {**json.loads(report().canonical()), "impact": "a\ud800b"},
    ],
)
def test_a_bad_submission_is_invalid(body):
    assert refusal(submission_request, body).code == "invalid"


@pytest.mark.parametrize(
    "body",
    [
        None,
        {"action": ["defer"]},
        {"action": "resolve", "id": MISSING, "if_rev": True, "reason": "r"},
        {"action": "resolve", "id": MISSING, "if_rev": 1, "reason": " "},
        {"action": "link", "id": MISSING, "if_rev": 1, "link": "fix"},
        {"action": "link", "id": MISSING, "if_rev": 1, "link": {"kind": "fix", "ref": "main"}},
        {"action": "link", "id": MISSING, "if_rev": 1, "link": {"kind": "repeat", "finding": MISSING}},
        {"action": "link", "id": MISSING, "if_rev": 1, "link": {"kind": "cause", "ref": "a" * 40}},
    ],
)
def test_a_bad_action_is_invalid(body):
    assert refusal(action_request, body).code == "invalid"


def test_a_decision_is_one_of_the_four():
    assert refusal(FindingDecision, "delete", MISSING, 1, "r").code == "invalid"


def test_a_refusal_never_quotes_what_it_refused():
    secret = "sentinel-text"
    for body in ({**json.loads(report().canonical()), secret: secret}, {"action": secret}, {"action": "defer", "id": secret}):
        call = action_request if "action" in body else submission_request
        assert secret not in json.dumps(refusal(call, body).reply())


def test_a_refusal_has_a_code_of_the_wire():
    with pytest.raises(ValueError):
        FindingRefused("nope", "x")
    assert FindingRefused("full", "f").reply() == {"ok": False, "code": "full", "error": "f"}


# ── The migration ─────────────────────────────────────────────────────────────────────────────────────────────


def test_a_rack_db_from_before_the_store_is_migrated_in_place_and_reopens(path):
    (before,) = [n for n, rung in enumerate(rack_db.MIGRATIONS) if "CREATE TABLE findings " in rung]
    conn = sqlite3.connect(path, isolation_level=None)
    for step, script in enumerate(rack_db.MIGRATIONS[:before]):
        conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {step + 1};\nCOMMIT;")
    conn.execute(
        "INSERT INTO memory_records (kind, scope_id, key, value, bytes, rev, author_lineage, author_name, updated_at)"
        " VALUES ('rack', '', ?, '\"written before\"', 16, 4, ?, 'rs-dev-a', 7)",
        (NOTE, LINEAGE_A),
    )
    conn.close()

    upgraded = store_at(path)
    assert upgraded.counts() == dict.fromkeys(FINDING_STATES, 0)
    made = upgraded.promote(FindingPromotion(NOTE, 4))
    assert made.wire()["note"] == {"key": NOTE, "rev": 4, "text": "written before", "updated_at": 7}
    decided = upgraded.transition(FindingDecision("dismiss", made.id, 1, "Expected"))
    with RackDb(path).read() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == rack_db.SCHEMA_VERSION
        assert conn.execute("SELECT value FROM memory_records").fetchone()[0] == '"written before"'

    reopened = store_at(path).detail(FindingDetailRead(made.id))
    assert reopened.finding == decided
    assert [(entry["kind"], entry.get("reason")) for entry in reopened.history] == [("decided", "Expected"), ("promoted", None)]
