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
from tldrack.finding_routes import FindingRoutes
from tldrack.fixes.landed import LandedFixes
from tldrack.findings import (
    FINDING_STATES,
    FindingDecision,
    FindingDetailRead,
    FindingEvidence,
    FindingFacts,
    FindingFixClaim,
    FindingLink,
    FindingMember,
    FindingObserver,
    FindingPageRead,
    FindingProblems,
    FindingProducer,
    FindingPromotion,
    FindingReceipt,
    FindingRefused,
    FindingStore,
    FindingSubmission,
    FindingUngroup,
    action_request,
    claim_request,
    counts_request,
    finding_next_state,
    finding_note_description,
    finding_problem,
    match_request,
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
        pull=place.get("pull"),
    )


def routes(store: FindingStore) -> FindingRoutes:
    """The routes' answers, for what each action replies."""
    landed = LandedFixes(lambda _argv, _timeout: (127, ""), lambda _key: None)
    return FindingRoutes(store, role_of=lambda _: None, turn_of=lambda _: None, summaries=dict, landed=landed)


def answer(store: FindingStore, memory: MemoryStore, step: dict) -> tuple[int, dict]:
    try:
        if "submit" in step or "fix" in step:
            producer = producer_of(EXCHANGE["producers"][step["as"]])
            if "fix" in step:
                claim = claim_request(step["fix"])
                if claim.proof is None:
                    return 200, store.claim(claim, producer).wire()
                receipt, resolution = store.claim_landed(claim, producer, store.problem_revs(claim.id), step.get("unproven"))
                return 200, {**receipt.wire(), "resolution": resolution}
            return 200, store.capture(submission_request(step["submit"]), producer).wire()
        if "act" in step:
            return 200, routes(store).act(step["act"])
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


def from_before_problems(reply: dict) -> dict:
    """A reply as a bridge from before problems gives it, which is what `steps` hold: schemas/tests/findings.test.ts."""

    def older(finding: dict | None) -> dict | None:
        added = ("same_as", "fix", "decided_at", "seen_at")
        return finding and {name: value for name, value in finding.items() if name not in added}

    said = {name: value for name, value in reply.items() if name != "problems"}
    said.update({name: older(said[name]) for name in ("finding", "current") if name in said})
    if "findings" in said:
        said["findings"] = [older(finding) for finding in said["findings"]]
    return said


def at_the_store(step: dict) -> bool:
    """Not a step the route refuses for who asks: an action with no secret, a claim from no pane (test_finding_routes.py)."""
    return step["reply"].get("code") not in ("not_operator", "no_writer")


@pytest.mark.parametrize("reopened", [False, True], ids=["one bridge", "a restart before every step"])
@pytest.mark.parametrize(
    "steps, as_said",
    [(EXCHANGE["steps"], from_before_problems), (EXCHANGE["problems"]["steps"], dict)],
    ids=["from before problems", "problems"],
)
def test_the_wire_exchange_replays_against_the_store(path, reopened, steps, as_said):
    """Every status and every reply, field for field, but for a refusal's wording."""
    ids = count(1)
    clock = Clock()

    def opened() -> tuple[FindingStore, MemoryStore]:
        db = RackDb(path)
        return FindingStore(db, clock=clock, new_id=lambda: f"f-{next(ids):012d}"), MemoryStore(db, clock=clock)

    store, memory = opened()
    for step in filter(at_the_store, steps):
        if reopened:
            store, memory = opened()
        clock.now = step["at"]
        status, reply = answer(store, memory, step)
        error = reply.pop("error", None)
        expected = {name: value for name, value in step["reply"].items() if name != "error"}
        assert (status, as_said(reply)) == (step["status"], expected), step["note"]
        assert (error is None) == (status == 200), step["note"]
        assert len(error or "") <= findings.FINDING_ERROR_MAX


def test_the_pull_request_that_an_audit_read_is_kept_with_each_report(path):
    """The exchange's `pulls`: on the finding and on its repeat, each with its own."""
    clock, said = Clock(), EXCHANGE["pulls"]
    store = FindingStore(RackDb(path), clock=clock, new_id=lambda: "f-000000000001")
    for step in said["steps"]:
        clock.now = step["at"]
        store.capture(submission_request(step["submit"]), producer_of(step["producer"]))
    assert store.detail(FindingDetailRead("f-000000000001")).wire() == said["reply"]
    (listed,) = store.page(read_request("")).wire()["findings"]
    assert listed["pull"] == said["reply"]["finding"]["pull"]


def problem_pulls(store: FindingStore, finding: str) -> tuple[str, ...]:
    with store.db.read() as conn:
        return FindingProblems(conn).pulls(finding)


def test_a_problem_is_of_its_pull_requests_while_every_report_of_it_came_from_one(path, store):
    first, second = (producer_of(step["producer"]) for step in EXCHANGE["pulls"]["steps"])
    assert first.pull is not None and second.pull is not None
    head = store.capture(report("audit-label-01"), first).id
    member = store.capture(report("audit-label-02"), second).id
    assert problem_pulls(store, head) == (first.pull,)
    join(store, member, head)
    store.capture(report("audit-label-03", repeats=member), second)
    store.claim(FindingFixClaim("fix-label-01", head, PULL), A)  # a fix is no report
    for one in (head, member):
        assert problem_pulls(store, one) == (first.pull, second.pull)
    store.capture(report("sub-label-04", repeats=member), A)
    assert problem_pulls(store, head) == () == problem_pulls(store, member)


@pytest.mark.parametrize(
    "steps, counts",
    [
        ("1 resolve 2", "2"),
        ("1 resolve 2 reopen", "2"),
        ("1 resolve reopen 2", "12"),
        ("1 resolve", "1"),
        ("1 resolve reopen resolve 2", "2"),
        ("1 resolve 2 reopen resolve reopen", "2"),
        ("1 resolve 2 reopen resolve", "12"),
        ("1 defer 2", "12"),
        ("1 defer reopen 2", "12"),
        ("1 dismiss reopen 2", "12"),
    ],
)
def test_a_report_that_was_resolved_counts_again_only_when_the_problem_was_reopened_before_the_next(store, steps, counts):
    """Each number is a report from a pull request of its own, all in one moment: what counts is the order they were written in."""
    pulls = {number: producer_of(step["producer"]) for number, step in zip("12", EXCHANGE["pulls"]["steps"], strict=True)}
    found = ""
    for rev, step in enumerate(steps.split()):
        if step in pulls:
            found = store.capture(report(f"audit-label-{rev}", **({"repeats": found} if found else {})), pulls[step]).id
        else:
            store.transition(FindingDecision(step, found, rev, "Because"))
    assert problem_pulls(store, found) == tuple(pulls[number].pull for number in counts)


def test_a_note_that_was_promoted_is_of_no_pull_request(path, store):
    note(path)
    promoted = store.promote(FindingPromotion(NOTE, 1)).id
    assert problem_pulls(store, promoted) == ()


PARSERS = {"submit": submission_request, "act": action_request, "fix": claim_request, "match": match_request}
INVALID = [
    (each["why"], door, each[door])
    for each in EXCHANGE["invalid"] + EXCHANGE["problems"]["invalid"]
    for door in PARSERS
    if door in each
]


@pytest.mark.parametrize("_why, door, body", INVALID, ids=[why for why, _, _ in INVALID])
def test_every_invalid_request_of_the_wire_is_refused(_why, door, body):
    assert refusal(PARSERS[door], body).code == "invalid"


@pytest.mark.parametrize("case", EXCHANGE["problems"]["standings"], ids=lambda case: case["why"])
def test_a_problem_stands_where_the_wire_says(case):
    said = finding_problem([FindingFacts(**each) for each in case["findings"]])
    assert (said.state, said.standing, said.fix) == (case["state"], case["standing"], case["fix"])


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
        lambda: cut.claim(FindingFixClaim("fix-label-01", made, PULL), B),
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


def test_counts_open_no_report(path, store):
    """The SQLite authorizer sees every column a statement reads: no report is among them, and only numbers come back."""
    made = store.capture(report(), A).id
    store.capture(report(repeats=made), B)
    store.claim(FindingFixClaim("fix-label-01", made, PULL), B)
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
    none = {"open": 0, "deferred": 0, "resolved": 0, "dismissed": 0}
    waits = {"open": 0, "fix_waits": 1, "came_back": 0}
    assert watched.counts() == {**none, "open": 1, "problems": waits}
    assert watched.counts(LINEAGE_B) == {**none, "problems": {**waits, "fix_waits": 0}}, "a repeat is no finding of B's"
    columns = {column for table, column in read if table == "findings" and column}
    assert columns == {"id", "seq", "state", "source_lineage", "created_at"}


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


# ── Problems ──────────────────────────────────────────────────────────────────────────────────────────────────

PULL = "https://example.com/pull/7"


def several(store: FindingStore, number: int) -> list[str]:
    return [
        store.capture(report(f"sub-group-{n:03d}"), agent(f"{n:08d}-0000-4000-8000-000000000000", "rs-dev")).id
        for n in range(number)
    ]


def standing(store: FindingStore, finding: str):
    found = store.detail(FindingDetailRead(finding)).finding
    assert found is not None
    return found


def join(store: FindingStore, finding: str, other: str):
    return store.link(FindingLink(finding, standing(store, finding).rev, "repeat", other))


def grouped(store: FindingStore, number: int) -> list[str]:
    """A problem of `number` findings, its head first."""
    head, *members = several(store, number)
    for member in members:
        join(store, member, head)
    return [head, *members]


def whole(store: FindingStore, problem: list[str], decision: str = "resolve", reason: str = "Fixed") -> FindingDecision:
    """A decision about a problem, as someone who reads it now sends it."""
    head, *members = [standing(store, finding) for finding in problem]
    return FindingDecision(decision, head.id, head.rev, reason, tuple(FindingMember(each.id, each.rev) for each in members))


def test_a_full_problem_is_resolved_whole_in_one_moment(store):
    problem = grouped(store, findings.FINDING_GROUP_MAX)
    head, *members = store.decide_problem(whole(store, problem))
    assert head.id == problem[0] and [each.id for each in members] == problem[:0:-1], "the head, then newest first"
    assert {(each.state, each.rev) for each in members} == {("resolved", 3)} and head.rev == 2
    assert len({each.decided_at for each in (head, *members)}) == 1
    assert store.counts()["resolved"] == len(problem)
    assert store.detail(FindingDetailRead(problem[-1])).history[0]["group"] == head.id


@pytest.mark.parametrize("cap, code", [("FINDING_HISTORY_MAX", "full"), ("FINDING_STORE_MAX_BYTES", "full")])
def test_a_problem_that_cannot_be_resolved_whole_is_not_resolved_at_all(path, store, monkeypatch, cap, code):
    """One member's history is full, or the store has room for some of the entries and not for all."""
    problem = grouped(store, 5)
    decision = whole(store, problem)
    if cap == "FINDING_HISTORY_MAX":
        store.link(FindingLink(problem[2], 2, "fix", "a" * 40))
        decision, limit = whole(store, problem), 3
    else:
        with RackDb(path).read() as conn:
            limit = conn.execute("SELECT SUM(bytes) FROM finding_entries").fetchone()[0] + 500  # an entry is about 170 bytes
    before = everything(path)
    monkeypatch.setattr(findings, cap, limit)
    assert refusal(store.decide_problem, decision).code == code
    assert everything(path) == before


def test_an_entry_that_fails_halfway_takes_the_whole_decision_with_it(path, store):
    problem = grouped(store, 5)
    decision, before = whole(store, problem), everything(path)
    with RackDb(path).write() as conn:
        conn.execute(
            "CREATE TRIGGER cut BEFORE INSERT ON finding_entries WHEN NEW.finding = 4 BEGIN SELECT RAISE(ABORT, 'cut'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="cut"):
        store.decide_problem(decision)
    assert everything(path) == before


def test_two_operators_who_read_one_problem_have_one_winner(path, store):
    problem = grouped(store, 3)
    resolve, dismiss = whole(store, problem), whole(store, problem, "dismiss", "Expected")
    won, lost = race(
        path,
        lambda db: store_at(path, db).decide_problem(resolve),
        lambda db: store_at(path, db).decide_problem(dismiss),
    )
    assert {each.state for each in won} == {"resolved"}
    assert (lost.code, lost.status) == ("stale_group", 409)
    assert lost.reply()["current"] == [each.wire() for each in won]


def test_a_member_that_joined_left_or_moved_makes_a_decision_stale(path, store):
    head, first, second, other = several(store, 4)
    join(store, first, head), join(store, second, head)
    for change in (
        lambda: join(store, other, head),
        lambda: store.ungroup(FindingUngroup(other, standing(store, other).rev)),
        lambda: store.claim(FindingFixClaim("fix-label-01", first, PULL), B),
        lambda: store.capture(report("sub-again-01", repeats=second), B),
        lambda: store.transition(FindingDecision("defer", first, standing(store, first).rev, "Later")),
    ):
        now = [each["id"] for each in refusal(store.decide_problem, FindingDecision("resolve", head, 1, "x", ())).more["current"]]
        decision = whole(store, now)
        change()
        before = everything(path)
        assert refusal(store.decide_problem, decision).code == "stale_group"
        assert everything(path) == before
    assert {each.state for each in store.decide_problem(whole(store, [head, first, second]))} == {"resolved"}


def test_a_problem_never_passes_its_cap_with_what_a_head_brings(path, store, monkeypatch):
    monkeypatch.setattr(findings, "FINDING_GROUP_MAX", 4)
    a, a1, b, b1, b2 = several(store, 5)
    join(store, a1, a), join(store, b1, b), join(store, b2, b)
    before = everything(path)
    assert refusal(join, store, a, b).code == "full" and refusal(join, store, b, a1).code == "full"
    assert everything(path) == before
    store.ungroup(FindingUngroup(b2, 2))
    assert join(store, b, a1).same_as == a
    assert [standing(store, each).same_as for each in (a1, b1, b2)] == [a, a, None]
    assert join(store, b1, a).rev == 3, "a full problem still takes a link that adds nothing to it"


def test_a_head_takes_its_members_along_and_back(store):
    a, b, b1, c = several(store, 4)
    join(store, b1, b), join(store, b, a), join(store, a, c)
    assert [standing(store, each).same_as for each in (a, b, b1, c)] == [c, c, c, None]
    assert store.ungroup(FindingUngroup(b, 2)).same_as is None
    assert [standing(store, each).same_as for each in (a, b1)] == [c, b]
    assert store.detail(FindingDetailRead(b)).history[0]["finding"] == c, "the head it was served with"


def unchecked(path: Path, finding: str, other: str) -> None:
    """A `repeat` link as a bridge from before problems stored it: whatever it named, with no check."""
    entry = {"kind": "linked", "actor": {"kind": "operator"}, "link": {"kind": "repeat", "finding": other}}
    text = json.dumps(entry, separators=(",", ":"))
    with RackDb(path).write() as conn:
        seq, rev = conn.execute("UPDATE findings SET rev = rev + 1 WHERE id = ? RETURNING seq, rev", (finding,)).fetchone()
        conn.execute(
            "INSERT INTO finding_entries (finding, rev, at, bytes, entry) VALUES (?, ?, 5, ?, ?)", (seq, rev, len(text), text)
        )


def test_the_links_of_an_older_bridge_group_in_the_order_they_were_made(path, store):
    a, b, c, d, e = several(store, 5)
    for finding, other in ((a, b), (b, c), (c, a), (d, a), (e, d)):
        unchecked(path, finding, other)
    # c → a would close a loop, so c stays the head; every other link lands on it.
    assert [standing(store, each).same_as for each in (a, b, c, d, e)] == [c, c, None, c, c]
    assert {each.same_as for each in store.page(FindingPageRead()).findings} == {None, c}
    assert store.counts()["problems"]["open"] == 1
    assert {each.state for each in store.decide_problem(whole(store, [c, a, b, d, e]))} == {"resolved"}
    assert store.ungroup(FindingUngroup(b, 3)).same_as is None
    assert standing(store, a).same_as == b, "a was linked to b before b joined c, so it leaves with b"


def test_an_older_bridges_links_never_make_a_problem_the_wire_cannot_hold(path, store, monkeypatch):
    monkeypatch.setattr(findings, "FINDING_GROUP_MAX", 3)
    head, *others = several(store, 5)
    for other in others:
        unchecked(path, other, head)
    assert [standing(store, each).same_as for each in others] == [head, head, None, None]
    assert len(refusal(store.decide_problem, FindingDecision("resolve", head, 1, "x", ())).more["current"]) == 3


def test_a_claim_and_a_report_share_their_producers_retry_ids(path, store):
    made = store.capture(report("sub-label-01"), A).id
    claimed = store.claim(FindingFixClaim("fix-label-01", made, PULL), A)
    before = everything(path)
    assert store.claim(FindingFixClaim("fix-label-01", made, PULL), A) == FindingReceipt(made, claimed.rev, replayed=True)
    for call, body in (
        (store.claim, FindingFixClaim("sub-label-01", made, PULL)),
        (store.claim, FindingFixClaim("fix-label-01", made, f"{PULL}1")),
        (store.capture, report("fix-label-01")),
    ):
        refused = refusal(call, body, A)
        assert (refused.code, refused.more) == ("submission_conflict", {"id": made})
    assert everything(path) == before


def test_a_claim_moves_no_state_and_no_reviewer_makes_one(path, store):
    made = store.capture(report(), A).id
    store.transition(FindingDecision("defer", made, 1, "Later"))
    store.claim(FindingFixClaim("fix-label-01", made, PULL), B)
    now = standing(store, made)
    assert (now.state, now.repeats, now.rev) == ("deferred", 0, 3) and now.seen_at == now.created_at
    assert now.fix is not None and (now.fix["ref"], now.fix["by"]) == (PULL, "agent")
    before = everything(path)
    audit = producer_of(EXCHANGE["producers"]["audit-1"])
    assert refusal(store.claim, FindingFixClaim("fix-label-02", made, PULL), audit).code == "no_writer"
    assert refusal(store.claim, FindingFixClaim("fix-label-02", MISSING, PULL), B).code == "unknown_finding"
    assert everything(path) == before


def test_the_newest_fix_is_the_last_one_whoever_named_it(store):
    made = store.capture(report(), A).id
    store.claim(FindingFixClaim("fix-label-01", made, PULL), B)
    assert store.link(FindingLink(made, 2, "fix", "a" * 40)).wire()["fix"]["by"] == "operator"
    store.claim(FindingFixClaim("fix-label-02", made, f"{PULL}1"), B)
    fix = standing(store, made).fix
    assert fix is not None and (fix["ref"], fix["by"]) == (f"{PULL}1", "agent")


@pytest.mark.parametrize("number", [2, 40])
def test_a_read_asks_as_many_questions_of_one_finding_as_of_a_page(path, store, number):
    problem = grouped(store, number)
    store.claim(FindingFixClaim("fix-label-01", problem[1], PULL), B)
    asked: list[str] = []

    class Counted(RackDb):
        def _open(self):
            conn = super()._open()
            conn.set_trace_callback(asked.append)
            return conn

    counted = FindingStore(Counted(path))
    counted.page(FindingPageRead(limit=1))  # opens the file
    for read in (lambda: counted.page(FindingPageRead(limit=100)), counted.counts):
        asked.clear()
        read()
        assert len([each for each in asked if each.startswith("SELECT")]) == 3, asked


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


def landed(store, made, submission_id="fix-label-01", ref=PULL, *, by=B, read=None, unproven=None) -> str:
    claim = FindingFixClaim(submission_id, made, ref, "Its label is read from the board")
    return store.claim_landed(claim, by, store.problem_revs(made) if read is None else read, unproven)[1]


def test_a_landed_claim_resolves_the_whole_problem_in_the_name_of_its_session(path, store):
    problem = grouped(store, 3)
    assert landed(store, problem[1]) == "resolved"
    for each in problem:
        detail = store.detail(FindingDetailRead(each)).wire()
        assert (detail["finding"]["state"], detail["finding"]["decided_by"]) == ("resolved", "agent")
        newest = detail["history"][0]
        assert (newest["actor"], newest["reason"]) == (B.observer.wire(), "Its label is read from the board")
    assert landed(store, problem[1]) == "resolved" and landed(store, problem[0], "fix-label-02", by=A) == "resolved"
    with store.db.read() as conn:
        assert [(m.by, m.decision) for m in findings.FindingProblems(conn).moves(problem[0]) if m.decision] == [
            ("agent", "resolve")
        ]


def test_a_claim_that_was_made_without_a_proof_can_ask_later(store):
    made = store.capture(report(), A).id
    store.claim(FindingFixClaim("fix-label-01", made, PULL), B)
    assert landed(store, made) == "resolved"


def test_what_moved_since_the_session_looked_is_not_resolved_and_its_claim_is_kept(store):
    made = store.capture(report(), A).id
    read = store.problem_revs(made)
    store.claim(FindingFixClaim("fix-label-09", made, f"{PULL}9"), A)
    assert landed(store, made, read=read) == "changed"
    assert store.detail(FindingDetailRead(made)).finding.fix["ref"] == PULL
    assert landed(store, made) == "resolved"


def test_a_session_overrules_nothing_that_the_operator_or_a_later_report_said(store):
    dismissed = store.capture(report(), A).id
    store.transition(FindingDecision("dismiss", dismissed, 1, "Not a bug"))
    assert landed(store, dismissed) == "decided"
    other = store.capture(report("sub-label-02"), A).id
    store.claim(FindingFixClaim("fix-label-02", other, PULL), B)
    store.claim(FindingFixClaim("fix-label-03", other, f"{PULL}1"), A)
    assert landed(store, other, "fix-label-02") == "other_fix"
    assert store.detail(FindingDetailRead(other)).finding.state == "open"


@pytest.mark.parametrize("ref", [PULL, f"{PULL}/files", f"{PULL}?w=1", "https://example.com/commit/" + "a" * 40])
def test_what_the_operator_reopened_no_session_resolves_whatever_link_it_names(store, ref):
    made = store.capture(report(), A).id
    assert landed(store, made) == "resolved"
    store.transition(FindingDecision("reopen", made, 3, "Still broken"))
    assert landed(store, made, "fix-label-02", ref) == "decided" and landed(store, made, "fix-label-03", ref, by=A) == "decided"
    assert store.detail(FindingDetailRead(made)).finding.state == "open"


def test_a_deferred_problem_that_was_taken_up_again_can_still_be_resolved(store):
    made = store.capture(report(), A).id
    for rev, decision in enumerate(("defer", "reopen"), 1):
        store.transition(FindingDecision(decision, made, rev, "Later"))
    reopened_at = store.clock()
    store.clock = lambda: reopened_at + 1
    assert landed(store, made) == "resolved"


def test_a_sessions_resolve_uses_none_of_the_room_kept_for_the_operator(path, store, monkeypatch):
    made = store.capture(report(), A).id
    store.claim(FindingFixClaim("fix-label-01", made, PULL), B)
    with RackDb(path).read() as conn:
        held = conn.execute("SELECT SUM(bytes) FROM finding_entries").fetchone()[0]
    monkeypatch.setattr(findings, "FINDING_STORE_MAX_BYTES", held + findings.FINDING_STORE_DECISION_BYTES)
    assert landed(store, made) == "full"
    assert store.transition(FindingDecision("resolve", made, 2, "Read it")).state == "resolved"


def test_with_no_room_for_the_decision_the_claim_is_kept(store, monkeypatch):
    made = store.capture(report(), A).id
    monkeypatch.setattr(findings, "FINDING_HISTORY_MAX", 2)
    assert landed(store, made) == "full"
    kept = store.detail(FindingDetailRead(made)).finding
    assert (kept.state, kept.rev) == ("open", 2)


def test_a_finding_that_holds_every_claim_still_takes_a_repeat_and_a_decision(store, monkeypatch):
    monkeypatch.setattr(findings, "FINDING_CLAIMS_MAX", 1)
    made = store.capture(report(), A).id
    store.claim(FindingFixClaim("fix-label-01", made, PULL), B)
    assert refusal(store.claim, FindingFixClaim("fix-label-02", made, PULL), B).code == "full"
    assert store.claim(FindingFixClaim("fix-label-01", made, PULL), B).replayed, "a retry still answers"
    assert store.capture(report("sub-again-01", repeats=made), B).rev == 3
    assert store.transition(FindingDecision("resolve", made, 3, "Fixed")).rev == 4


def test_a_producers_claims_count_with_its_reports(store, monkeypatch):
    monkeypatch.setattr(findings, "FINDING_PRODUCER_MAX", 2)
    made = store.capture(report(), A).id
    store.claim(FindingFixClaim("fix-label-01", made, PULL), A)
    assert refusal(store.claim, FindingFixClaim("fix-label-02", made, PULL), A).code == "full"
    assert refusal(store.capture, report("sub-label-02"), A).code == "full"
    assert store.claim(FindingFixClaim("fix-label-02", made, PULL), B).rev == 3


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
            (store.claim, FindingFixClaim("fix-label-01", made, PULL), B),
        ):
            assert refusal(write, *args).code == "full"

    reports_are_refused()
    assert everything(path) == before
    assert store.capture(report("sub-label-01"), A).replayed, "a retry still answers"
    assert store.transition(FindingDecision("resolve", made, 1, "Fixed")).state == "resolved"
    assert store.transition(FindingDecision("reopen", made, 2, "Still there")).state == "open"
    assert store.link(FindingLink(made, 3, "repeat", other)).rev == 4
    assert [each.rev for each in store.decide_problem(whole(store, [other, made]))] == [2, 5]
    assert store.ungroup(FindingUngroup(made, 5)).rev == 6
    reports_are_refused()
    assert store_at(path).detail(FindingDetailRead(made)).finding.rev == 6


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
        lambda: FindingProducer(A.observer, LINEAGE_A, "x", revision="c" * 40, pull=PULL),
        lambda: FindingProducer(
            FindingObserver("reviewer", "audit-1", "review"), LINEAGE_A, "x", revision="c" * 40, pull="pr-690"
        ),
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


def test_a_problem_past_its_cap_or_named_twice_is_no_decision(store):
    """The parser refuses too many before it reads any; the decision itself holds the same bounds, whoever makes it."""
    names = [f"f-{n:012d}" for n in range(findings.FINDING_GROUP_MAX)]
    body = {"action": "resolve", "id": MISSING, "if_rev": 1, "reason": "r", "group": True}
    assert refusal(action_request, {**body, "members": [{"id": each, "if_rev": 1} for each in names]}).code == "invalid"
    full = action_request({**body, "members": [{"id": each, "if_rev": 1} for each in names[1:]]})
    assert isinstance(full, FindingDecision) and full.members is not None and len(full.members) == len(names) - 1
    everyone = tuple(FindingMember(each, 1) for each in names)
    for members in (everyone, (everyone[0], everyone[0]), (FindingMember(MISSING, 1),)):
        assert refusal(FindingDecision, "resolve", MISSING, 1, "r", members).code == "invalid"
    with pytest.raises(ValueError, match="decide_problem"):
        store.transition(full)


def test_a_claim_needs_a_retry_id_of_the_wires():
    assert refusal(FindingFixClaim, "short", MISSING, PULL).code == "invalid"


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
    none_wait = {"open": 0, "fix_waits": 0, "came_back": 0}
    assert upgraded.counts() == {**dict.fromkeys(FINDING_STATES, 0), "problems": none_wait}
    made = upgraded.promote(FindingPromotion(NOTE, 4))
    assert made.wire()["note"] == {"key": NOTE, "rev": 4, "text": "written before", "updated_at": 7}
    decided = upgraded.transition(FindingDecision("dismiss", made.id, 1, "Expected"))
    with RackDb(path).read() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == rack_db.SCHEMA_VERSION
        assert conn.execute("SELECT value FROM memory_records").fetchone()[0] == '"written before"'

    reopened = store_at(path).detail(FindingDetailRead(made.id))
    assert reopened.finding == decided
    assert [(entry["kind"], entry.get("reason")) for entry in reopened.history] == [("decided", "Expected"), ("promoted", None)]
