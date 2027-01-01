"""The automatic reviews' names, and what the file itself holds about them (`_SCHEMA_V48` of `rack_db.py`), before anything
writes a row: the constants of `review_wire.py` against the wire's own replies, `schemas/tests/fixtures/reviews-auto.json`, then
the rung's rules and a file from before it. `schemas/tests/twins.test.ts` holds each constant to the TypeScript owner."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from tldrack import rack_db
from tldrack.fixes.wire import FIX_HELD
from tldrack.rack_db import RackDb
from tldrack.review_store import REVIEW_STATES
from tldrack.review_wire import (
    REVIEW_AUTO_DAYS,
    REVIEW_AUTO_LIMIT_DEFAULT,
    REVIEW_AUTO_LIMIT_MAX,
    REVIEW_AUTO_LIMIT_MIN,
    REVIEW_AUTO_NEEDS,
    REVIEW_AUTO_REPO_RE,
    REVIEW_AUTO_SKIPS,
    REVIEW_AUTO_STATES,
    REVIEW_AUTO_WAITS,
    AutoDay,
    AutoNow,
    AutoRow,
    AutoView,
)

WIRE = json.loads((Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/reviews-auto.json").read_text(encoding="utf-8"))
VIEWS = [view["reply"] for view in WIRE["views"]]
(BEFORE,) = [n for n, rung in enumerate(rack_db.MIGRATIONS) if "CREATE TABLE auto_reviews " in rung]
RUNG = rack_db.MIGRATIONS[BEFORE]
LINK = "https://github.com/Sample-Org/Recipe-Box/pull/693"

# ── The wire ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_every_reply_has_the_fields_of_its_kind():
    for view in VIEWS:
        assert set(view) == set(AutoView.__annotations__)
        assert all(set(day) == set(AutoDay.__annotations__) for day in [view["today"], *view["days"]])
        assert all(set(row) == set(AutoRow.__annotations__) for row in view["recent"])
        assert view["now"] is None or set(view["now"]) == set(AutoNow.__annotations__)
        assert len(view["days"]) == REVIEW_AUTO_DAYS and view["limit_max"] == REVIEW_AUTO_LIMIT_MAX


def test_every_word_of_a_reply_has_its_name():
    rows = [row for view in VIEWS for row in view["recent"]]
    assert {row["state"] for row in rows} == set(REVIEW_AUTO_STATES)
    assert {row["reason"] for row in rows} - {None} == set(REVIEW_AUTO_SKIPS)
    assert all(REVIEW_AUTO_REPO_RE.fullmatch(row["repo"]) for row in rows)
    assert {need for view in VIEWS for need in view["needs"]} == set(REVIEW_AUTO_NEEDS)
    assert {view["waits"] for view in VIEWS} >= {"day_full", "busy", "billed", "restart"} <= set(REVIEW_AUTO_WAITS)


# ── The file ──────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def db(tmp_path: Path) -> RackDb:
    return RackDb(tmp_path / "rack.sqlite")


def write(db: RackDb, sql: str, *values: object) -> None:
    with db.write() as conn:
        assert conn.execute(sql, values).rowcount == 1


def audit(conn: sqlite3.Connection, number: int, state: str = "reserved", sent_at: float | None = None, **more: object) -> str:
    """One audit of a pull request, as `review_store.py` stores it."""
    name = f"audit-{number:012d}"
    over = state in ("complete", "incomplete")
    row = {
        "id": name,
        "lineage": "a0",
        "conversation": "c1",
        "turn": f"pr-{number}",
        "scope": "pull_request",
        "revision": "c0" * 20,
        "label": "rs-dev-a",
        "attempt": 1,
        "model": "opus",
        "evidence_digest": "sha256:" + "e" * 64,
        "requested_at": 1,
        "sent_at": sent_at,
        "ended_at": 3 if over else None,
        "state": state,
        "reason": "interrupted" if state == "incomplete" else None,
        "freshness": "{}",
        "saves": "[]",
        "bytes": 1,
        **more,
    }
    marks = ", ".join("?" * len(row))
    conn.execute(f"INSERT INTO review_audits ({', '.join(row)}) VALUES ({marks})", tuple(row.values()))
    return name


def pull(conn: sqlite3.Connection, number: int = 693, **more: object) -> None:
    """One pull request that waits."""
    row = {
        "repo": "sample-org/recipe-box",
        "number": number,
        "url": LINK,
        "title": "Show servings on the card",
        "lineage": "a0",
        "opened_at": 1,
        "seen_at": 2,
        "state": "waiting",
        "at": 2,
        **more,
    }
    conn.execute(f"INSERT INTO auto_reviews ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))


def test_the_file_knows_the_words_and_the_limits_of_the_wire():
    """They are written out in SQL, where the wire's cannot be read."""
    (words,) = re.findall(r"reason IN \(([^)]*)\)", RUNG)
    assert tuple(re.findall(r"'(\w+)'", words)) == REVIEW_AUTO_SKIPS
    assert f"a_day BETWEEN {REVIEW_AUTO_LIMIT_MIN} AND {REVIEW_AUTO_LIMIT_MAX}" in RUNG
    assert REVIEW_AUTO_LIMIT_MIN <= REVIEW_AUTO_LIMIT_DEFAULT <= REVIEW_AUTO_LIMIT_MAX
    assert set(REVIEW_STATES) >= {"reserved", "running"}


def test_a_pull_request_is_there_once_whatever_the_case_of_its_repository(db):
    with db.write() as conn:
        pull(conn)
        pull(conn, repo="sample-org/other")
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"), db.write() as conn:
        pull(conn)
    with pytest.raises(sqlite3.IntegrityError, match="lower"), db.write() as conn:
        pull(conn, repo="Sample-Org/Recipe-Box")


@pytest.mark.parametrize(
    "wrong",
    [
        {"state": "sent"},
        {"state": "skipped"},
        {"state": "skipped", "reason": "bored"},
        {"reason": "closed"},
        {"state": "bound"},
        {"state": "bound", "audit": "audit-nowhere"},
        {"number": 0},
    ],
    ids=str,
)
def test_a_row_that_contradicts_itself_is_refused(db, wrong):
    with pytest.raises(sqlite3.IntegrityError), db.write() as conn:
        pull(conn, **wrong)


def bound_to(state: str, sent_at: float | None) -> Callable[[sqlite3.Connection], None]:
    def make(conn: sqlite3.Connection) -> None:
        pull(conn, state="bound", audit=audit(conn, 693, state, sent_at))

    return make


@pytest.mark.parametrize(
    "make",
    [
        lambda conn: pull(conn, state="skipped", reason="docs_only"),
        bound_to("reserved", None),
        bound_to("running", 2),
        bound_to("complete", 2),
        bound_to("incomplete", 2),
    ],
    ids=["skipped", "about to be sent", "running", "with a report", "sent, and no report"],
)
def test_a_pull_request_that_is_settled_gets_no_second_review(db, make):
    with db.write() as conn:
        make(conn)
    for change in ("state = 'waiting', audit = NULL, reason = NULL", "tries = 9"):
        with pytest.raises(sqlite3.IntegrityError, match="stays skipped|gets no other"):
            write(db, f"UPDATE auto_reviews SET {change}")
    with pytest.raises(sqlite3.IntegrityError, match="never removed"):
        write(db, "DELETE FROM auto_reviews")


def test_one_whose_attempt_ended_unsent_waits_again_and_can_be_bound_to_the_next(db):
    with db.write() as conn:
        bound_to("incomplete", None)(conn)
    write(db, "UPDATE auto_reviews SET state = 'waiting', audit = NULL, tries = 1")
    with db.write() as conn:
        again = audit(conn, 694)
        conn.execute("UPDATE auto_reviews SET state = 'bound', audit = ?", (again,))
    with db.read() as conn:
        assert conn.execute("SELECT state, audit, tries FROM auto_reviews").fetchone()[:] == ("bound", again, 1)


SEAT = '{"session": "rs-dev-a"}'


def seat(db: RackDb) -> str | None:
    with db.read() as conn:
        return conn.execute("SELECT seat FROM auto_reviews").fetchone()[0]


@pytest.mark.parametrize("skip", ["state = 'skipped', reason = 'closed'", "audit = NULL, state = 'skipped', reason = 'gave_up'"])
def test_a_seat_is_kept_while_its_pull_request_waits_and_dropped_once_it_is_skipped(db, skip):
    with db.write() as conn:
        tried = audit(conn, 693, "incomplete")
        pull(conn, seat=SEAT, **({"state": "bound", "audit": tried} if "gave_up" in skip else {}))
    write(db, "UPDATE auto_reviews SET at = 9")  # still a draft
    assert seat(db) == SEAT
    write(db, f"UPDATE auto_reviews SET {skip}")
    assert seat(db) is None
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"), db.write() as conn:
        pull(conn, 694, seat="rs-dev-a")


@pytest.mark.parametrize(
    ("sent_at", "reason", "kept"),
    [(2, "interrupted", None), (2, None, None), (None, "cancelled", None), (None, "interrupted", SEAT)],
    ids=["sent, and no report", "with a report", "cancelled before it was sent", "unsent, so it waits again"],
)
def test_a_seat_is_dropped_once_the_review_is_over(db, sent_at, reason, kept):
    """One that is running may still be written: its session was renamed."""
    with db.write() as conn:
        pull(conn, state="bound", audit=audit(conn, 693, "running" if sent_at else "reserved", sent_at), seat="{}")
    write(db, "UPDATE auto_reviews SET seat = ?", SEAT)
    write(db, "UPDATE review_audits SET saves = '[1]'")
    assert seat(db) == SEAT
    write(
        db,
        "UPDATE review_audits SET state = ?, reason = ?, ended_at = 3",
        "incomplete" if reason is not None else "complete",
        reason,
    )
    assert seat(db) == kept


def test_every_column_but_the_seat_is_held_once_a_pull_request_is_settled(db):
    """A trigger names its columns, so a new one would be left out of it."""
    with db.read() as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(auto_reviews)")}
        held = dict(conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'auto_reviews'"))
    of = {name: set(found[1].split(", ")) for name, sql in held.items() if (found := re.search(r"UPDATE OF ([\w, ]+) ON", sql))}
    for name in ("auto_reviews_skipped_once", "auto_reviews_sent_once"):
        assert of[name] | of["auto_reviews_pull_fixed"] == columns - {"seat"}


def test_which_pull_request_it_is_never_changes(db):
    with db.write() as conn:
        pull(conn)
    for change in ("repo = 'sample-org/other'", "number = 1", "opened_at = 9", "seen_at = 9"):
        with pytest.raises(sqlite3.IntegrityError, match="stays of its pull request"):
            write(db, f"UPDATE auto_reviews SET {change}")
    write(db, "UPDATE auto_reviews SET title = 'Show the servings', lineage = 'b0', at = 9")


def test_there_is_one_switch_and_one_limit_within_its_bounds(db):
    write(db, "INSERT INTO auto_review_switch (one, since) VALUES (1, NULL)")
    write(db, "INSERT INTO auto_review_limit (one, a_day) VALUES (1, ?)", REVIEW_AUTO_LIMIT_MAX)
    for table, values in (("auto_review_switch", "2, 5"), ("auto_review_limit", "2, 5")):
        with pytest.raises(sqlite3.IntegrityError):
            write(db, f"INSERT INTO {table} VALUES ({values})")
    for wrong in (REVIEW_AUTO_LIMIT_MIN - 1, REVIEW_AUTO_LIMIT_MAX + 1):
        with pytest.raises(sqlite3.IntegrityError):
            write(db, "UPDATE auto_review_limit SET a_day = ?", wrong)


def test_the_link_of_an_audit_is_of_a_pull_request_and_is_said_once(db):
    with db.write() as conn:
        audit(conn, 693, "complete", 2, usage="{}", counts="{}")
        audit(conn, 694, turn="turn-a-4", scope="turn")
    write(db, "UPDATE review_audits SET pull = ? WHERE turn = 'pr-693'", LINK)  # also of one that is over
    write(db, "UPDATE review_audits SET pull = ? WHERE turn = 'pr-693'", LINK)
    for other in (None, f"{LINK}0"):
        with pytest.raises(sqlite3.IntegrityError, match="stays of its pull request"):
            write(db, "UPDATE review_audits SET pull = ? WHERE turn = 'pr-693'", other)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        write(db, "UPDATE review_audits SET pull = ? WHERE scope = 'turn'", LINK)


def test_a_job_has_one_reason_for_which_it_is_held_and_any_word_of_the_wire_fits(db):
    """V28's CHECK takes its four words and no others: each later one has the other column, which gives way to the first."""
    (jobs,) = [rung for rung in rack_db.MIGRATIONS if "CREATE TABLE fix_jobs " in rung]
    (words,) = re.findall(r"held IN \(([^)]*)\)", jobs)
    first = tuple(re.findall(r"'(\w+)'", words))
    assert FIX_HELD[: len(first)] == first
    write(db, "INSERT INTO fix_jobs (id, subject, repository, state, at) VALUES ('FIX-1', 'f-1', 'x', 'queued', 1)")
    for word in FIX_HELD:
        column, other = ("held", "held_for") if word in first else ("held_for", "held")
        write(db, f"UPDATE fix_jobs SET {column} = ?, {other} = NULL", word)
        assert reasons(db) == ((word, None) if word in first else (None, word))


def reasons(db: RackDb) -> tuple[str | None, str | None]:
    with db.read() as conn:
        held, held_for = conn.execute("SELECT held, held_for FROM fix_jobs").fetchone()
    return held, held_for


@pytest.mark.parametrize(
    ("change", "held"),
    [
        ("held = NULL, lineage = 'd1', session = 'FIX-1', started_at = 2, state = 'starting', settled_at = NULL", None),
        ("held = 'no_account'", "no_account"),
        ("held = NULL, state = 'stopped', settled_at = 2", None),
    ],
    ids=["claim", "hold", "stop"],
)
def test_an_older_bridge_moves_a_job_that_waits_for_a_pull_request(db, change, held):
    """What it writes, from before the rung: it never heard of `held_for`, and after a way back the file is opened by it."""
    write(
        db,
        "INSERT INTO fix_jobs (id, subject, repository, state, at, held_for) VALUES ('FIX-1', 'f-1', 'x', 'queued', 1, 'pull_open')",
    )
    write(db, f"UPDATE fix_jobs SET {change} WHERE seq = 1")
    assert reasons(db) == (held, None)


# ── The migration ─────────────────────────────────────────────────────────────────────────────────────────────


def test_a_rack_db_from_before_the_rung_is_migrated_in_place_and_reopens(tmp_path):
    path = tmp_path / "rack.sqlite"
    conn = sqlite3.connect(path, isolation_level=None)
    for step, script in enumerate(rack_db.MIGRATIONS[:BEFORE]):
        conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {step + 1};\nCOMMIT;")
    kept = audit(conn, 693, "complete", 2, usage="{}", counts="{}")
    conn.execute("INSERT INTO review_reports (audit, report) VALUES (1, '{}')")
    conn.execute(
        "INSERT INTO fix_jobs (id, subject, repository, state, held, at) VALUES ('FIX-1', 'f-1', 'x', 'queued', 'failed', 1)"
    )
    conn.close()

    for _ in range(2):  # opened twice, each time as a new bridge
        with RackDb(path).read() as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == rack_db.SCHEMA_VERSION
            assert conn.execute("SELECT id, state, pull FROM review_audits").fetchone()[:] == (kept, "complete", None)
            kept_job = conn.execute("SELECT id, held, held_for, start_now FROM fix_jobs").fetchone()
            assert kept_job[:] == ("FIX-1", "failed", None, None)
            assert conn.execute("SELECT COUNT(*) FROM auto_reviews").fetchone()[0] == 0, "nothing from before is reviewed"
            assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
