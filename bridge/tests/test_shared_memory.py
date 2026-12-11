"""Shared memory's store (shared_memory.py): one writer per contested revision, the loser refused with what was
committed, revisions that never come back, scopes that partition keys, caps that refuse and never evict, and a
rack.sqlite from before the store that migrates in place."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs

import pytest

from tldrack import rack_db, shared_memory
from tldrack.rack_db import RackDb
from tldrack.shared_memory import (
    MemoryAuthor,
    MemoryRefused,
    MemoryScope,
    MemoryStore,
    StaleRev,
    value_issue,
)

A = MemoryAuthor("a0a0a0a0-0000-4000-8000-00000000000a", "rs-dev-a")
B = MemoryAuthor("b0b0b0b0-0000-4000-8000-00000000000b", "rs-dev-b")
RACK = MemoryScope.rack()
EXCHANGE = Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/shared-memory-exchange.json"


class Clock:
    def __init__(self, now: float = 1_797_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "rack.sqlite"


@pytest.fixture
def store(path: Path) -> MemoryStore:
    return MemoryStore(RackDb(path), clock=Clock())


def other(path: Path) -> MemoryStore:
    """A second writer on its own RackDb: its own lock and its own connections, as another process has."""
    return MemoryStore(RackDb(path), clock=Clock(1_797_000_100.0))


# ── The wire's two-agent exchange, replayed against the store ─────────────────────────────────────────────────


def _drop_times(reply):
    if isinstance(reply, dict):
        return {k: _drop_times(v) for k, v in reply.items() if k != "updated_at"}
    if isinstance(reply, list):
        return [_drop_times(v) for v in reply]
    return reply


def test_the_wire_exchange_replays_against_the_store(store):
    """Every status and reply of schemas/tests/fixtures/shared-memory-exchange.json, apart from updated_at."""
    exchange = json.loads(EXCHANGE.read_text(encoding="utf-8"))
    authors = {pane: MemoryAuthor(**author) for pane, author in exchange["authors"].items()}
    for step in exchange["steps"]:
        try:
            if "post" in step:
                post = step["post"]
                scope = MemoryScope(post["scope"], "")
                if post["op"] == "set":
                    record = store.set(
                        scope, post["key"], if_rev=post["if_rev"], value=post["value"], author=authors[step["pane"]]
                    )
                    status, reply = 200, {"ok": True, "record": record.wire()}
                else:
                    removed = store.rm(scope, post["key"], if_rev=post["if_rev"])
                    status, reply = 200, {"ok": True, "scope": post["scope"], "key": post["key"], "removed_rev": removed}
            else:
                query = {k: v[0] for k, v in parse_qs(step["get"]).items()}
                scope = MemoryScope(query.pop("scope"), "")
                if "key" in query:
                    got = store.get(scope, query["key"])
                    status, reply = 200, {"record": got.wire() if got else None}
                else:
                    page = store.list(
                        scope,
                        prefix=query.get("prefix", ""),
                        limit=int(query.get("limit", shared_memory.MEMORY_LIST_DEFAULT)),
                        before=int(query["before"]) if "before" in query else None,
                    )
                    status, reply = 200, page.wire()
        except MemoryRefused as refused:
            status, reply = refused.status, refused.reply()
        assert (status, _drop_times(reply)) == (step["status"], _drop_times(step["reply"])), step["note"]


# ── One writer per contested revision ─────────────────────────────────────────────────────────────────────────


class HeldDb(RackDb):
    """A RackDb whose next write stops after its body ran and before COMMIT, holding the file's write lock."""

    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.inside = threading.Event()
        self.release = threading.Event()

    @contextmanager
    def write(self):
        with super().write() as conn:
            yield conn
            self.inside.set()
            assert self.release.wait(10), "the test never released the held write"


def _race(path: Path, first, second):
    """`first` runs on a held RackDb and stops just before its COMMIT; `second` runs on an independent one meanwhile.
    Returns (first's result, second's result or the refusal it raised, whether second finished before the release)."""
    held = HeldDb(path)
    store_one, store_two = MemoryStore(held, clock=Clock()), other(path)
    results: dict[str, object] = {}

    def run(name, call, store_):
        try:
            results[name] = call(store_)
        except MemoryRefused as refused:
            results[name] = refused

    one = threading.Thread(target=run, args=("one", first, store_one))
    one.start()
    assert held.inside.wait(10)
    two = threading.Thread(target=run, args=("two", second, store_two))
    two.start()
    two.join(0.3)
    early = not two.is_alive()
    held.release.set()
    one.join(10)
    two.join(10)
    return results["one"], results["two"], early


def test_a_create_create_race_has_one_winner_and_the_loser_sees_it(path):
    won, lost, early = _race(
        path,
        lambda s: s.set(RACK, "notes/k", if_rev=0, value="a", author=A),
        lambda s: s.set(RACK, "notes/k", if_rev=0, value="b", author=B),
    )
    assert not early, "the second writer waited for the first one's transaction"
    assert won.rev == 1 and won.value == "a"
    assert isinstance(lost, StaleRev) and lost.status == 409
    assert lost.current == won, "the loser reads the committed record"
    assert other(path).get(RACK, "notes/k").value == "a"


def test_an_update_update_race_at_one_rev_has_one_winner(path, store):
    store.set(RACK, "k", if_rev=0, value=1, author=A)
    won, lost, _ = _race(
        path,
        lambda s: s.set(RACK, "k", if_rev=1, value=2, author=A),
        lambda s: s.set(RACK, "k", if_rev=1, value=3, author=B),
    )
    assert won.rev == 2 and isinstance(lost, StaleRev) and lost.current == won
    assert store.get(RACK, "k").value == 2


def test_an_update_beats_a_delete_at_the_same_rev(path, store):
    store.set(RACK, "k", if_rev=0, value=1, author=A)
    won, lost, _ = _race(
        path,
        lambda s: s.set(RACK, "k", if_rev=1, value=2, author=A),
        lambda s: s.rm(RACK, "k", if_rev=1),
    )
    assert won.rev == 2 and isinstance(lost, StaleRev) and lost.current == won
    assert lost.message == "k is at rev 2, not 1"
    assert store.get(RACK, "k").value == 2


def test_a_delete_beats_an_update_at_the_same_rev(path, store):
    store.set(RACK, "k", if_rev=0, value=1, author=A)
    removed, lost, _ = _race(
        path,
        lambda s: s.rm(RACK, "k", if_rev=1),
        lambda s: s.set(RACK, "k", if_rev=1, value=2, author=B),
    )
    assert removed == 1
    assert isinstance(lost, StaleRev) and lost.current is None and lost.reply()["current"] is None
    assert store.get(RACK, "k") is None


def test_many_independent_writers_at_one_rev_have_exactly_one_winner(path, store):
    writers = [other(path) for _ in range(8)]
    gate = threading.Barrier(len(writers))
    outcomes: list[object] = [None] * len(writers)

    def run(i):
        gate.wait()
        try:
            outcomes[i] = writers[i].set(RACK, "contested", if_rev=0, value=i, author=A)
        except MemoryRefused as refused:
            outcomes[i] = refused

    threads = [threading.Thread(target=run, args=(i,)) for i in range(len(writers))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    winners = [o for o in outcomes if not isinstance(o, MemoryRefused)]
    assert len(winners) == 1
    assert all(isinstance(o, StaleRev) and o.current == winners[0] for o in outcomes if o is not winners[0])


def test_concurrent_writers_on_distinct_keys_all_land_with_distinct_revs(path, store):
    writers = [other(path) for _ in range(8)]
    gate = threading.Barrier(len(writers))
    errors: list[BaseException] = []

    def run(i):
        gate.wait()
        try:
            writers[i].set(RACK, f"observations/o{i}", if_rev=0, value=i, author=B)
        except BaseException as error:  # noqa: BLE001 - reported below
            errors.append(error)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(len(writers))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert not errors
    page = store.list(RACK, prefix="observations/")
    assert sorted(r.key for r in page.records) == sorted(f"observations/o{i}" for i in range(8))
    assert [r.rev for r in page.records] == list(range(8, 0, -1))


# ── Revisions never come back ─────────────────────────────────────────────────────────────────────────────────


def test_a_recreated_key_never_accepts_an_old_rev(store):
    assert store.set(RACK, "k", if_rev=0, value=1, author=A).rev == 1
    assert store.set(RACK, "k", if_rev=1, value=2, author=A).rev == 2
    assert store.rm(RACK, "k", if_rev=2) == 2
    with pytest.raises(StaleRev) as gone:
        store.set(RACK, "k", if_rev=2, value=3, author=B)
    assert gone.value.current is None and gone.value.message == "k does not exist"
    with pytest.raises(StaleRev):
        store.rm(RACK, "k", if_rev=2)
    again = store.set(RACK, "k", if_rev=0, value=4, author=A)
    assert again.rev == 3, "an rm takes no rev; the next set takes the next one"
    for old in (1, 2):
        with pytest.raises(StaleRev) as stale:
            store.set(RACK, "k", if_rev=old, value=5, author=B)
        assert stale.value.current == again
        with pytest.raises(StaleRev):
            store.rm(RACK, "k", if_rev=old)


def test_a_create_over_an_existing_key_is_stale(store):
    first = store.set(RACK, "k", if_rev=0, value=1, author=A)
    with pytest.raises(StaleRev) as stale:
        store.set(RACK, "k", if_rev=0, value=2, author=B)
    assert stale.value.current == first and stale.value.message == "k is at rev 1, not 0"


def test_a_failed_write_takes_no_rev(store):
    store.set(RACK, "k", if_rev=0, value=1, author=A)
    with pytest.raises(StaleRev):
        store.set(RACK, "k", if_rev=7, value=2, author=A)
    with pytest.raises(MemoryRefused):
        store.set(RACK, "k", if_rev=1, value=float("nan"), author=A)
    assert store.set(RACK, "k", if_rev=1, value=3, author=A).rev == 2


def test_reopen_keeps_records_and_the_counter(path, store):
    store.set(RACK, "a", if_rev=0, value={"x": [1, "é", None]}, author=A)
    store.set(RACK, "b", if_rev=0, value=True, author=B)
    store.rm(RACK, "b", if_rev=2)
    reopened = other(path)
    record = reopened.get(RACK, "a")
    assert record.value == {"x": [1, "é", None]} and record.author == A and record.rev == 1
    assert reopened.get(RACK, "b") is None
    assert reopened.set(RACK, "b", if_rev=0, value=False, author=B).rev == 3


# ── Scopes partition keys ─────────────────────────────────────────────────────────────────────────────────────


def test_scopes_partition_keys_and_count_revs_apart(store):
    run_a, run_b = MemoryScope.run("R1211-ab61"), MemoryScope.run("R1211-2cab")
    session = MemoryScope.session(A.lineage)
    for i, scope in enumerate((RACK, run_a, run_b, session)):
        assert store.set(scope, "same", if_rev=0, value=i, author=A).rev == 1
    assert [store.get(s, "same").value for s in (RACK, run_a, run_b, session)] == [0, 1, 2, 3]
    store.rm(run_a, "same", if_rev=1)
    assert store.get(run_a, "same") is None and store.get(run_b, "same").value == 2
    assert store.set(run_b, "same", if_rev=1, value=9, author=B).rev == 2
    assert [r.key for r in store.list(session).records] == ["same"]
    assert store.get(MemoryScope.session(B.lineage), "same") is None
    assert store.get(run_a, "same") is None and store.set(run_a, "same", if_rev=0, value=0, author=A).rev == 2


def test_a_scope_holds_its_own_shape_of_id():
    with pytest.raises(MemoryRefused) as rack_id:
        MemoryScope("rack", "R1211-ab61")
    assert rack_id.value.code == "invalid"
    for kind, bad in (("run", ""), ("run", "R1211-AB61"), ("session", "rs-dev-a"), ("session", "")):
        with pytest.raises(MemoryRefused) as refused:
            MemoryScope(kind, bad)
        assert refused.value.code == "no_scope"
    with pytest.raises(MemoryRefused):
        MemoryScope("everyone", "")


# ── Lists ─────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_list_pages_newest_first_by_rev(store):
    for i in range(5):
        store.set(RACK, f"k{i}", if_rev=0, value=i, author=A)
    store.set(RACK, "k1", if_rev=2, value="moved", author=A)  # rev 6: the newest now
    first = store.list(RACK, limit=2)
    assert [(r.key, r.rev) for r in first.records] == [("k1", 6), ("k4", 5)] and first.next_before == 5
    second = store.list(RACK, limit=2, before=first.next_before)
    assert [r.key for r in second.records] == ["k3", "k2"] and second.next_before == 3
    third = store.list(RACK, limit=2, before=second.next_before)
    assert [r.key for r in third.records] == ["k0"] and third.next_before is None
    exact = store.list(RACK, limit=5)
    assert len(exact.records) == 5 and exact.next_before is None


def test_a_prefix_is_literal_text_never_a_pattern(store):
    for key in ("a_b", "axb", "a.b", "a/b", "ab"):
        store.set(RACK, key, if_rev=0, value=key, author=A)
    assert [r.key for r in store.list(RACK, prefix="a_").records] == ["a_b"]
    assert [r.key for r in store.list(RACK, prefix="a.").records] == ["a.b"]
    assert [r.key for r in store.list(RACK, prefix="a/").records] == ["a/b"]
    assert len(store.list(RACK, prefix="a").records) == 5
    assert store.list(RACK, prefix="b").records == ()


# ── Caps refuse and never evict ───────────────────────────────────────────────────────────────────────────────


def test_a_full_scope_refuses_a_create_and_keeps_every_row(store, monkeypatch):
    monkeypatch.setattr(shared_memory, "MEMORY_SCOPE_MAX_KEYS", 3)
    for i in range(3):
        store.set(RACK, f"k{i}", if_rev=0, value=i, author=A)
    with pytest.raises(MemoryRefused) as full:
        store.set(RACK, "k3", if_rev=0, value=3, author=A)
    assert full.value.code == "full" and full.value.status == 507
    assert sorted(r.key for r in store.list(RACK).records) == ["k0", "k1", "k2"]
    assert store.set(RACK, "k0", if_rev=1, value="updated", author=A).rev == 4, "an update needs no new key"
    assert store.set(MemoryScope.run("R1211-ab61"), "k3", if_rev=0, value=3, author=A).rev == 1, "another scope has room"
    store.rm(RACK, "k1", if_rev=2)
    assert store.set(RACK, "k3", if_rev=0, value=3, author=A).rev == 5


def test_scope_bytes_refuse_growth_and_allow_shrinking(store, monkeypatch):
    monkeypatch.setattr(shared_memory, "MEMORY_SCOPE_MAX_BYTES", 20)
    store.set(RACK, "a", if_rev=0, value="x" * 8, author=A)  # 10 bytes with its quotes
    store.set(RACK, "b", if_rev=0, value="y" * 8, author=A)  # 20: at the cap, not past it
    with pytest.raises(MemoryRefused) as full:
        store.set(RACK, "a", if_rev=1, value="x" * 9, author=A)
    assert full.value.code == "full" and "scope" in full.value.message
    assert store.get(RACK, "a").value == "x" * 8
    monkeypatch.setattr(shared_memory, "MEMORY_SCOPE_MAX_BYTES", 5)  # a lowered cap: already over it
    assert store.set(RACK, "a", if_rev=1, value="x", author=A).rev == 3, "a write that shrinks is never refused"
    with pytest.raises(MemoryRefused):
        store.set(RACK, "c", if_rev=0, value=1, author=A)


def test_store_bytes_count_every_scope_together(store, monkeypatch):
    monkeypatch.setattr(shared_memory, "MEMORY_STORE_MAX_BYTES", 20)
    store.set(RACK, "a", if_rev=0, value="x" * 8, author=A)
    store.set(MemoryScope.session(A.lineage), "a", if_rev=0, value="y" * 8, author=A)
    with pytest.raises(MemoryRefused) as full:
        store.set(MemoryScope.run("R1211-ab61"), "a", if_rev=0, value=1, author=A)
    assert full.value.code == "full" and "store" in full.value.message
    assert store.get(RACK, "a") is not None and store.get(MemoryScope.session(A.lineage), "a") is not None


def test_a_scope_that_used_every_rev_is_full(path, store, monkeypatch):
    store.set(RACK, "k", if_rev=0, value=1, author=A)
    monkeypatch.setattr(shared_memory, "MEMORY_REV_MAX", 1)
    with pytest.raises(MemoryRefused) as full:
        store.set(RACK, "j", if_rev=0, value=1, author=A)
    assert full.value.code == "full"
    with RackDb(path).read() as conn:
        assert conn.execute("SELECT last_rev FROM memory_scopes").fetchone()[0] == 1


# ── Arguments are checked by the store itself ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("key", ["", ".", "..", "-flag", "a//b", "a/", "/a", "a b", "a/../b", "ü", "k" * 129, 7])
def test_a_bad_key_is_invalid(store, key):
    with pytest.raises(MemoryRefused) as refused:
        store.set(RACK, key, if_rev=0, value=1, author=A)
    assert refused.value.code == "invalid"
    with pytest.raises(MemoryRefused):
        store.get(RACK, key)


def test_the_longest_key_is_fine(store):
    assert store.set(RACK, "k" * 128, if_rev=0, value=1, author=A).rev == 1


@pytest.mark.parametrize("if_rev", [-1, True, 1.0, "1", None, shared_memory.MEMORY_REV_MAX + 1])
def test_a_bad_if_rev_is_invalid(store, if_rev):
    with pytest.raises(MemoryRefused) as refused:
        store.set(RACK, "k", if_rev=if_rev, value=1, author=A)
    assert refused.value.code == "invalid"


def test_rm_never_takes_rev_zero(store):
    with pytest.raises(MemoryRefused) as refused:
        store.rm(RACK, "k", if_rev=0)
    assert refused.value.code == "invalid"


@pytest.mark.parametrize(
    "limit, before, prefix",
    [(0, None, ""), (201, None, ""), (True, None, ""), (10, 0, ""), (10, -3, ""), (10, None, "a b"), (10, None, "/a")],
)
def test_a_bad_list_request_is_invalid(store, limit, before, prefix):
    with pytest.raises(MemoryRefused) as refused:
        store.list(RACK, limit=limit, before=before, prefix=prefix)
    assert refused.value.code == "invalid"


def _nested(depth):
    value: object = 0
    for _ in range(depth):
        value = [value]
    return value


@pytest.mark.parametrize(
    "value, issue",
    [
        (float("nan"), "finite"),
        (float("inf"), "finite"),
        ({"a": [1, float("-inf")]}, "finite"),
        ({1: "x"}, "keys are text"),
        ((1, 2), "never tuple"),
        ({"s": {1, 2}}, "never set"),
        (b"bytes", "never bytes"),
        ("\ud800", "valid Unicode"),
        ({"\udfff": 1}, "valid Unicode"),
        (_nested(33), "nests at most 32"),
        ("x" * (16 * 1024 - 1), "at most 16384 bytes"),
    ],
)
def test_a_value_that_is_not_storable_says_why(store, value, issue):
    assert issue in (value_issue(value) or "")
    with pytest.raises(MemoryRefused) as refused:
        store.set(RACK, "k", if_rev=0, value=value, author=A)
    assert refused.value.code == "invalid"
    assert store.get(RACK, "k") is None


@pytest.mark.parametrize("value", [None, True, 0, -1.5, 2**70, "", "é" * 100, [], {}, _nested(32), "x" * (16 * 1024 - 2)])
def test_a_storable_value_round_trips(store, value):
    assert value_issue(value) is None
    store.set(RACK, "k", if_rev=0, value=value, author=A)
    assert store.get(RACK, "k").value == value


def test_a_value_is_counted_as_compact_utf8_json(store):
    # 2 bytes per é, plus the quotes: 8191 é is 16384 bytes (the cap), 8192 is 16386
    assert value_issue("é" * 8191) is None
    assert value_issue("é" * 8192) is not None


def test_a_write_needs_a_real_author():
    with pytest.raises(MemoryRefused) as refused:
        MemoryAuthor("not-a-lineage", "x")
    assert refused.value.code == "no_writer" and refused.value.status == 403
    with pytest.raises(MemoryRefused):
        MemoryAuthor(A.lineage, "")
    with pytest.raises(MemoryRefused):
        MemoryAuthor(A.lineage, "n" * 201)


def test_every_refusal_code_is_the_wires():
    assert dict(shared_memory.MEMORY_REFUSALS) == {
        "invalid": 400,
        "no_writer": 403,
        "stale_rev": 409,
        "no_scope": 422,
        "full": 507,
    }
    with pytest.raises(ValueError):
        MemoryRefused("nope", "x")
    assert MemoryRefused("full", "f").reply() == {"ok": False, "code": "full", "error": "f"}


# ── The migration ─────────────────────────────────────────────────────────────────────────────────────────────


def test_a_populated_rack_db_from_before_the_store_is_migrated_in_place(path):
    before = rack_db.SCHEMA_VERSION - 1
    conn = sqlite3.connect(path, isolation_level=None)
    for step, script in enumerate(rack_db.MIGRATIONS[:before]):
        conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {step + 1};\nCOMMIT;")
    conn.execute(
        "INSERT INTO lead_runs (id, title, lead_identity, parallel_max, spawn_cap, state, created_at, worker_model, repo)"
        " VALUES ('R0001-abcd', 'kept', 'x', 2, 4, 'open', 0, 'sonnet', 'tldrack')"
    )
    conn.execute(
        "INSERT INTO decisions (key, source, title, detail, opened_at, blocking, state, fingerprint)"
        " VALUES ('D-1', 'lead', 'which?', 'd', 0, 1, 'open', 'f')"
    )
    conn.execute("INSERT INTO typed_queue (session, kind, text, queued_at) VALUES ('s', 'tell', 'hi', 0)")
    conn.close()

    store = MemoryStore(RackDb(path), clock=Clock())
    assert store.get(RACK, "k") is None
    assert store.set(RACK, "k", if_rev=0, value="v", author=A).rev == 1
    with RackDb(path).read() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == rack_db.SCHEMA_VERSION
        assert conn.execute("SELECT title, worker_model, repo FROM lead_runs").fetchone()[:] == ("kept", "sonnet", "tldrack")
        assert conn.execute("SELECT title, state FROM decisions").fetchone()[:] == ("which?", "open")
        assert conn.execute("SELECT text FROM typed_queue").fetchone()[0] == "hi"
        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'index')")}
        assert {"memory_scopes", "memory_records", "memory_records_rev"} <= names


def test_the_database_itself_refuses_two_records_at_one_rev(path, store):
    store.set(RACK, "a", if_rev=0, value=1, author=A)
    with pytest.raises(sqlite3.IntegrityError), RackDb(path).write() as conn:
        conn.execute(
            "INSERT INTO memory_records (kind, scope_id, key, value, bytes, rev, author_lineage, author_name, updated_at)"
            " VALUES ('rack', '', 'b', '1', 1, 1, ?, 'x', 0)",
            (A.lineage,),
        )


def test_independent_openers_of_a_fresh_file_climb_the_ladder_once(path):
    """Two processes (here, RackDb objects with their own locks) opening a fresh file at once: one climbs, the
    others wait on its write lock and find nothing left to do."""
    openers = [RackDb(path) for _ in range(16)]
    gate = threading.Barrier(len(openers))
    errors: list[BaseException] = []

    def run(db):
        gate.wait()
        try:
            with db.read() as conn:
                conn.execute("SELECT COUNT(*) FROM memory_records").fetchone()
        except BaseException as error:  # noqa: BLE001 - reported below
            errors.append(error)

    threads = [threading.Thread(target=run, args=(db,)) for db in openers]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert not errors
    with RackDb(path).read() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == rack_db.SCHEMA_VERSION


def test_a_rung_that_fails_leaves_the_file_as_it_was(path, monkeypatch):
    monkeypatch.setattr(rack_db, "MIGRATIONS", (*rack_db.MIGRATIONS, "CREATE TABLE late (x);\nCREATE TABLE late (x);"))
    monkeypatch.setattr(rack_db, "SCHEMA_VERSION", len(rack_db.MIGRATIONS))
    with pytest.raises(sqlite3.OperationalError), RackDb(path).read():
        pass
    conn = sqlite3.connect(path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'").fetchone()[0] == 0
    finally:
        conn.close()


def test_a_rung_is_split_where_sqlite_says_a_statement_ends():
    script = "-- a note; with a semicolon\nCREATE TABLE t (x TEXT DEFAULT 'a;b');\nINSERT INTO t VALUES ('c;d');\n"
    assert [s.strip() for s in rack_db._statements(script)] == [
        "-- a note; with a semicolon\nCREATE TABLE t (x TEXT DEFAULT 'a;b');",
        "INSERT INTO t VALUES ('c;d');",
    ]
    with pytest.raises(ValueError):
        list(rack_db._statements("CREATE TABLE t (x TEXT DEFAULT 'open"))
