"""rack.sqlite's connections: kept between operations, with nothing carried from one to the next."""

from __future__ import annotations

import os
import shutil
import sqlite3
import stat
import threading

import pytest

from tldrack.rack_db import KEPT_MAX, RackDb


class Counted(RackDb):
    """Counts the connections it opened."""

    opened = 0

    def _open(self) -> sqlite3.Connection:
        self.opened += 1
        return super()._open()


ADD = "INSERT INTO memory_probe (name) VALUES (?)"


@pytest.fixture
def db(tmp_path):
    made = Counted(tmp_path / "rack.sqlite")
    with made.write() as conn:
        conn.execute("CREATE TABLE memory_probe (name TEXT)")
    return made


def names(db: RackDb) -> list[str]:
    with db.read() as conn:
        return [row["name"] for row in conn.execute("SELECT name FROM memory_probe ORDER BY rowid")]


def add(db: RackDb, *added: str) -> None:
    with db.write() as conn:
        for name in added:
            conn.execute(ADD, (name,))


def test_operations_in_a_row_share_one_connection(db):
    for number in range(20):
        add(db, str(number))
        assert len(names(db)) == number + 1
    assert db.opened == 1


def test_a_read_inside_a_write_has_its_own_connection_and_sees_nothing_uncommitted(db):
    with db.write() as conn:
        conn.execute(ADD, ("later",))
        assert names(db) == []
    assert names(db) == ["later"]
    assert db.opened == 2


@pytest.mark.parametrize("cursor_of", [lambda conn: conn, lambda conn: conn.cursor()])
def test_a_cursor_left_half_read_does_not_pin_the_next_operation_to_its_snapshot(db, cursor_of):
    add(db, "a", "b", "c")
    with db.read() as conn:
        half_read = cursor_of(conn).execute("SELECT name FROM memory_probe")
        half_read.fetchone()
    add(db, "d")
    assert names(db) == ["a", "b", "c", "d"]
    with pytest.raises(sqlite3.ProgrammingError):
        half_read.fetchone()


def test_a_transaction_a_read_left_open_ends_with_it(db):
    with db.read() as conn:
        conn.execute("BEGIN")
        assert conn.execute("SELECT count(*) FROM memory_probe").fetchone()[0] == 0
    add(db, "a")
    assert names(db) == ["a"]
    assert db.opened == 1


def test_a_write_that_raises_leaves_nothing_behind(db):
    with pytest.raises(ValueError), db.write() as conn:
        conn.execute(ADD, ("half",))
        raise ValueError
    assert names(db) == []


def test_a_file_that_was_replaced_is_opened_again(db, tmp_path):
    add(db, "old")
    other = RackDb(tmp_path / "other.sqlite")
    with other.write() as conn:
        conn.execute("CREATE TABLE memory_probe (name TEXT)")
        conn.execute(ADD, ("new",))
    os.replace(other.path, db.path)
    for suffix in ("-wal", "-shm"):
        db.path.with_name(db.path.name + suffix).unlink(missing_ok=True)
    assert names(db) == ["new"]


def test_the_main_file_alone_is_whole_after_a_write(db, tmp_path):
    add(db, "kept")
    copy = tmp_path / "copy.sqlite"
    shutil.copyfile(db.path, copy)
    assert names(RackDb(copy)) == ["kept"]


def test_threads_never_share_a_connection_and_only_a_few_are_kept(db):
    together, seen = threading.Barrier(KEPT_MAX + 4), []

    def read():
        with db.read() as conn:
            together.wait(timeout=10)
            seen.append(id(conn))
            together.wait(timeout=10)

    threads = [threading.Thread(target=read) for _ in range(KEPT_MAX + 4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(set(seen)) == KEPT_MAX + 4
    assert len(db._kept) == KEPT_MAX


def test_the_file_and_its_side_files_are_the_operators_alone(db):
    add(db, "a")
    for path in db.path.parent.glob("rack.sqlite*"):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600, path.name
