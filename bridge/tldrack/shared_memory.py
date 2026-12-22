"""Shared memory's store: small JSON values the rack's sessions keep under a scope and a key, each write naming the
revision it read.

THE WIRE is `schemas/src/shared-memory.ts`'s: the shapes, the bounds and the refusals. The bounds and refusals below are
its Python twin, pinned by `schemas/tests/twins.test.ts`; change one side and that test fails until the other follows.

A SCOPE is a kind and an id (`MemoryScope`). The kind is what a request names; the id is what the bridge resolves from
the writing pane (the route's job, never the request's): `rack` has the one empty id, `run` a LEAD run id, `session` a
session's lineage, so a rename keeps it. Ids partition keys: the same key in two scopes is two records.

A REVISION comes from a counter per scope (`memory_scopes.last_rev`) that never goes back and is never deleted. Each
successful `set` takes the next number; an `rm` takes none. So no two records of a scope share a rev (the unique index
says so too), a key removed and made again gets a rev past every rev it had (a writer holding an old one can never land
on the new record), and rev order is write order: the list is newest first by rev and its cursor is a rev.

ONE TRANSACTION PER WRITE. `set` and `rm` read the key's rev, compare it to `if_rev`, check the caps, take the next rev
and write, all inside one `RackDb.write()`: `BEGIN IMMEDIATE` takes the file's write lock before the read, so two
writers at one rev, in this process or another, run one after the other. The second reads what the first committed
and is refused with it (`StaleRev.current`); nothing is retried on anyone's behalf.

FULL IS A REFUSAL, NEVER AN EVICTION. A create past `MEMORY_SCOPE_MAX_KEYS`, or a write that grows a scope past
`MEMORY_SCOPE_MAX_BYTES` or the store past `MEMORY_STORE_MAX_BYTES`, is refused and what is stored stays. A write that
does not grow the total is never refused for size, so a store already over a cap (a cap lowered by a later release) can
still be shrunk by its writers.

VALUES STAY ON THEIR ROUTE. Nothing here logs a value or a key; the route serves a value only on `GET /memory`.

REQUESTS ARE STRICT (`read_request`, `write_request`: the twins of `parse_memory_query` and
`memory_write_request_schema`). A parameter or a field the wire does not name is refused, never dropped: a body that
carries an author or a scope id is asking to write as someone else, and the answer is a 400 that stores nothing. Who
writes, and which id a scope kind means, is the route's alone (`main.py` § Shared memory), read from the caller's pane.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import time
from urllib.parse import parse_qs
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from tldrack.lead.runs import RUN_ID_RE
from tldrack.plans import LINEAGE
from tldrack.rack_db import RackDb

# ── The twin of schemas/src/shared-memory.ts ──────────────────────────────────────────────────────────────────────
# Bounds, scopes and refusals: owned by schemas/src/shared-memory.ts — see the note there.

MEMORY_ROUTE = "/memory"
MEMORY_SCOPES = ("rack", "run", "session")
MEMORY_KEY_MAX = 128
MEMORY_VALUE_MAX_BYTES = 16 * 1024
MEMORY_VALUE_MAX_DEPTH = 32
MEMORY_BODY_MAX_BYTES = 36 * 1024
MEMORY_SCOPE_MAX_KEYS = 1000
MEMORY_SCOPE_MAX_BYTES = 2 * 1024 * 1024
MEMORY_STORE_MAX_BYTES = 64 * 1024 * 1024
MEMORY_LIST_DEFAULT = 50
MEMORY_LIST_MAX = 200
MEMORY_REV_MAX = 9007199254740991
MEMORY_KEY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)*")
MEMORY_PREFIX_RE = re.compile(r"(?:[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)*/?)?")
MEMORY_REFUSALS: Mapping[str, int] = MappingProxyType(
    {"invalid": 400, "no_writer": 403, "stale_rev": 409, "no_scope": 422, "full": 507}
)

#: An author's display name: the wire's `memory_author_schema.name`.
AUTHOR_NAME_MAX = 200


# ── Refusals ──────────────────────────────────────────────────────────────────────────────────────────────────


class MemoryRefused(Exception):
    """A refused read or write: `code` is a key of MEMORY_REFUSALS, `status` its HTTP status, `reply()` the body."""

    def __init__(self, code: str, message: str) -> None:
        if code not in MEMORY_REFUSALS:
            raise ValueError(f"unknown refusal {code!r}")
        super().__init__(message)
        self.code = code
        self.message = message

    @property
    def status(self) -> int:
        return MEMORY_REFUSALS[self.code]

    def reply(self) -> dict[str, Any]:
        return {"ok": False, "code": self.code, "error": self.message}


class StaleRev(MemoryRefused):
    """`if_rev` is not the key's rev. `current` is the record as committed now, or None when the key is gone."""

    def __init__(self, message: str, current: MemoryRecord | None) -> None:
        super().__init__("stale_rev", message)
        self.current = current

    def reply(self) -> dict[str, Any]:
        return {**super().reply(), "current": self.current.wire() if self.current is not None else None}


def _invalid(message: str) -> MemoryRefused:
    return MemoryRefused("invalid", message)


# ── Scopes, authors, records ──────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class MemoryScope:
    """One partition of keys: a kind (what the wire names) and the id the bridge resolved for it."""

    kind: str
    id: str

    def __post_init__(self) -> None:
        if self.kind not in MEMORY_SCOPES:
            raise _invalid(f"a scope is one of {', '.join(MEMORY_SCOPES)}")
        if self.kind == "rack" and self.id != "":
            raise _invalid("the rack scope has no id")
        if self.kind == "run" and not (isinstance(self.id, str) and RUN_ID_RE.fullmatch(self.id)):
            raise MemoryRefused("no_scope", "a run scope is a LEAD run id")
        if self.kind == "session" and not (isinstance(self.id, str) and LINEAGE.fullmatch(self.id)):
            raise MemoryRefused("no_scope", "a session scope is a session lineage id")

    @classmethod
    def rack(cls) -> MemoryScope:
        return cls("rack", "")

    @classmethod
    def run(cls, run_id: str) -> MemoryScope:
        return cls("run", run_id)

    @classmethod
    def session(cls, lineage: str) -> MemoryScope:
        return cls("session", lineage)


@dataclass(frozen=True)
class MemoryAuthor:
    """Who wrote a record: the session's lineage (stable) and its name when it wrote (a label)."""

    lineage: str
    name: str

    def __post_init__(self) -> None:
        if not (isinstance(self.lineage, str) and LINEAGE.fullmatch(self.lineage)):
            raise MemoryRefused("no_writer", "a write needs the writing session's lineage")
        if not (isinstance(self.name, str) and 1 <= len(self.name) <= AUTHOR_NAME_MAX):
            raise MemoryRefused("no_writer", f"a writer's name is 1 to {AUTHOR_NAME_MAX} characters")

    def wire(self) -> dict[str, str]:
        return {"lineage": self.lineage, "name": self.name}


@dataclass(frozen=True)
class MemoryRecord:
    scope: MemoryScope
    key: str
    value: Any
    rev: int
    author: MemoryAuthor
    updated_at: float

    def wire(self) -> dict[str, Any]:
        """`memory_record_schema`: the scope by kind only; its id never leaves the bridge."""
        return {
            "scope": self.scope.kind,
            "key": self.key,
            "value": self.value,
            "rev": self.rev,
            "author": self.author.wire(),
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class MemoryPage:
    """One list reply: newest first; `next_before` is the cursor for the next, older page, None at the end."""

    records: tuple[MemoryRecord, ...]
    next_before: int | None

    def wire(self) -> dict[str, Any]:
        return {"records": [record.wire() for record in self.records], "next_before": self.next_before}


# ── Values ────────────────────────────────────────────────────────────────────────────────────────────────────


def value_issue(value: object) -> str | None:
    """Why `value` cannot be stored, or None. The twin of `memory_value_issue`: walked without recursion and stopped
    at the depth cap before anything serializes it, so a hostile value costs a bounded walk."""
    return _encode(value)[1]


def _encode(value: object) -> tuple[str, str | None]:
    """The value's compact JSON (`MEMORY_VALUE_MAX_BYTES` counts its UTF-8 bytes) and None, or "" and the issue."""
    stack: list[tuple[object, int]] = [(value, 0)]
    while stack:
        node, depth = stack.pop()
        if node is None or isinstance(node, (str, bool, int)):
            continue
        if isinstance(node, float):
            if not math.isfinite(node):
                return "", "a number in a value must be finite"
            continue
        if not isinstance(node, (list, dict)):
            return "", f"a value is JSON, never {type(node).__name__}"
        if depth >= MEMORY_VALUE_MAX_DEPTH:
            return "", f"a value nests at most {MEMORY_VALUE_MAX_DEPTH} deep"
        if isinstance(node, dict):
            if not all(isinstance(name, str) for name in node):
                return "", "an object's keys are text"
            children: Any = node.values()
        else:
            children = node
        stack.extend((child, depth + 1) for child in children)
    text = json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError:
        return "", "a value's text is valid Unicode (no lone surrogates)"
    if size > MEMORY_VALUE_MAX_BYTES:
        return "", f"a value is at most {MEMORY_VALUE_MAX_BYTES} bytes of compact JSON"
    return text, None


# ── Arguments ─────────────────────────────────────────────────────────────────────────────────────────────────


def _key(key: object) -> str:
    if not (isinstance(key, str) and len(key) <= MEMORY_KEY_MAX and MEMORY_KEY_RE.fullmatch(key)):
        raise _invalid(
            f"a key is at most {MEMORY_KEY_MAX} characters: segments of letters, digits, '.', '_' and '-' joined by '/'"
        )
    return key


def _prefix(prefix: object) -> str:
    if not (isinstance(prefix, str) and len(prefix) <= MEMORY_KEY_MAX and MEMORY_PREFIX_RE.fullmatch(prefix)):
        raise _invalid("a prefix is empty or the start of a key")
    return prefix


def _int(name: str, value: object, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise _invalid(f"{name} is an integer from {low} to {high}")
    return value


# ── The store ─────────────────────────────────────────────────────────────────────────────────────────────────

_COLUMNS = "kind, scope_id, key, value, rev, author_lineage, author_name, updated_at"


def _record(row: sqlite3.Row) -> MemoryRecord:
    return MemoryRecord(
        scope=MemoryScope(row["kind"], row["scope_id"]),
        key=row["key"],
        value=json.loads(row["value"]),
        rev=row["rev"],
        author=MemoryAuthor(row["author_lineage"], row["author_name"]),
        updated_at=row["updated_at"],
    )


def _row(conn: sqlite3.Connection, scope: MemoryScope, key: str) -> sqlite3.Row | None:
    return conn.execute(
        f"SELECT {_COLUMNS}, bytes FROM memory_records WHERE kind = ? AND scope_id = ? AND key = ?",
        (scope.kind, scope.id, key),
    ).fetchone()


def read_record(conn: sqlite3.Connection, scope: MemoryScope, key: str) -> MemoryRecord | None:
    """The record as `conn` sees it, for a caller that must read it inside its own transaction (findings.py `promote`)."""
    row = _row(conn, scope, _key(key))
    return _record(row) if row is not None else None


class MemoryStore:
    """Shared memory in rack.sqlite. Every method validates its own arguments: the route's checks are the first fence,
    not the only one."""

    def __init__(self, db: RackDb, *, clock: Callable[[], float] = time.time) -> None:
        self.db = db
        self.clock = clock

    def get(self, scope: MemoryScope, key: str) -> MemoryRecord | None:
        with self.db.read() as conn:
            return read_record(conn, scope, key)

    def list(
        self, scope: MemoryScope, *, prefix: str = "", limit: int = MEMORY_LIST_DEFAULT, before: int | None = None
    ) -> MemoryPage:
        """Newest first by rev. `prefix` is literal text (`substr`, never `LIKE`: `_` and `.` are characters)."""
        prefix = _prefix(prefix)
        limit = _int("limit", limit, 1, MEMORY_LIST_MAX)
        sql = f"SELECT {_COLUMNS} FROM memory_records WHERE kind = ? AND scope_id = ?"
        args: list[object] = [scope.kind, scope.id]
        if before is not None:
            sql += " AND rev < ?"
            args.append(_int("before", before, 1, MEMORY_REV_MAX))
        if prefix:
            sql += " AND substr(key, 1, ?) = ?"
            args += [len(prefix), prefix]
        sql += " ORDER BY rev DESC LIMIT ?"
        args.append(limit + 1)
        with self.db.read() as conn:
            rows = conn.execute(sql, args).fetchall()
        records = tuple(_record(row) for row in rows[:limit])
        return MemoryPage(records, records[-1].rev if len(rows) > limit else None)

    def set(self, scope: MemoryScope, key: str, *, if_rev: int, value: object, author: MemoryAuthor) -> MemoryRecord:
        """Write `value` at `key` if its rev is still `if_rev` (0: it does not exist yet). The record as written."""
        key = _key(key)
        if_rev = _int("if_rev", if_rev, 0, MEMORY_REV_MAX)
        text, issue = _encode(value)
        if issue is not None:
            raise _invalid(issue)
        size = len(text.encode("utf-8"))
        if not isinstance(author, MemoryAuthor):
            raise MemoryRefused("no_writer", "a write needs its author")
        with self.db.write() as conn:
            row = _row(conn, scope, key)
            _check_rev(key, if_rev, row)
            old = row["bytes"] if row is not None else 0
            self._check_caps(conn, scope, key_is_new=row is None, old=old, new=size)
            conn.execute(
                "INSERT OR IGNORE INTO memory_scopes (kind, scope_id, last_rev) VALUES (?, ?, 0)", (scope.kind, scope.id)
            )
            rev = (
                conn.execute(
                    "SELECT last_rev FROM memory_scopes WHERE kind = ? AND scope_id = ?", (scope.kind, scope.id)
                ).fetchone()[0]
                + 1
            )
            if rev > MEMORY_REV_MAX:
                raise MemoryRefused("full", "this scope has used every revision")
            conn.execute("UPDATE memory_scopes SET last_rev = ? WHERE kind = ? AND scope_id = ?", (rev, scope.kind, scope.id))
            at = float(self.clock())
            conn.execute(
                "INSERT INTO memory_records (kind, scope_id, key, value, bytes, rev, author_lineage, author_name, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (kind, scope_id, key) DO UPDATE SET value = excluded.value, bytes = excluded.bytes,"
                " rev = excluded.rev, author_lineage = excluded.author_lineage, author_name = excluded.author_name,"
                " updated_at = excluded.updated_at",
                (scope.kind, scope.id, key, text, size, rev, author.lineage, author.name, at),
            )
        return MemoryRecord(scope, key, json.loads(text), rev, author, at)

    def rm(self, scope: MemoryScope, key: str, *, if_rev: int) -> int:
        """Remove `key` if its rev is still `if_rev` (never 0: removing what is absent proves nothing). The rev removed."""
        key = _key(key)
        if_rev = _int("if_rev", if_rev, 1, MEMORY_REV_MAX)
        with self.db.write() as conn:
            row = _row(conn, scope, key)
            _check_rev(key, if_rev, row)
            conn.execute("DELETE FROM memory_records WHERE kind = ? AND scope_id = ? AND key = ?", (scope.kind, scope.id, key))
        return if_rev

    @staticmethod
    def _check_caps(conn: sqlite3.Connection, scope: MemoryScope, *, key_is_new: bool, old: int, new: int) -> None:
        keys, scope_bytes = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(bytes), 0) FROM memory_records WHERE kind = ? AND scope_id = ?",
            (scope.kind, scope.id),
        ).fetchone()
        if key_is_new and keys >= MEMORY_SCOPE_MAX_KEYS:
            raise MemoryRefused("full", f"this scope holds {MEMORY_SCOPE_MAX_KEYS} keys, the most it may: remove one first")
        if new <= old:
            return
        if scope_bytes - old + new > MEMORY_SCOPE_MAX_BYTES:
            raise MemoryRefused("full", f"this scope would pass {MEMORY_SCOPE_MAX_BYTES} bytes of values")
        store_bytes = conn.execute("SELECT COALESCE(SUM(bytes), 0) FROM memory_records").fetchone()[0]
        if store_bytes - old + new > MEMORY_STORE_MAX_BYTES:
            raise MemoryRefused("full", f"the store would pass {MEMORY_STORE_MAX_BYTES} bytes of values")


def _check_rev(key: str, if_rev: int, row: sqlite3.Row | None) -> None:
    rev = row["rev"] if row is not None else 0
    if rev == if_rev:
        return
    if row is None:
        raise StaleRev(f"{key} does not exist", None)
    raise StaleRev(f"{key} is at rev {rev}, not {if_rev}", _record(row))


# ── Requests ──────────────────────────────────────────────────────────────────────────────────────────────────

#: A query's integer: plain decimal, no sign, no leading zero (the wire's `QUERY_INT_RE`).
_QUERY_INT_RE = re.compile(r"0|[1-9][0-9]{0,15}")
#: More parameters than any read takes; past it the query is refused unread.
_QUERY_FIELDS_MAX = 8
_GET_PARAMS = frozenset({"scope", "key"})
_LIST_PARAMS = frozenset({"scope", "prefix", "limit", "before"})
_WRITE_FIELDS = {"set": frozenset({"op", "scope", "key", "if_rev", "value"}), "rm": frozenset({"op", "scope", "key", "if_rev"})}


@dataclass(frozen=True)
class MemoryRead:
    """`GET /memory`: one key (`key` set) or a page of the scope (`key` None)."""

    scope: str
    key: str | None = None
    prefix: str = ""
    limit: int = MEMORY_LIST_DEFAULT
    before: int | None = None


@dataclass(frozen=True)
class MemoryWrite:
    """`POST /memory`: `set` carries `value`, `rm` does not."""

    op: str
    scope: str
    key: str
    if_rev: int
    value: Any = None


def _scope_kind(kind: object) -> str:
    if not (isinstance(kind, str) and kind in MEMORY_SCOPES):
        raise _invalid(f"scope is one of {', '.join(MEMORY_SCOPES)}")
    return kind


def query_fields(query: str, ints: Collection[str] = ()) -> dict[str, str | int]:
    """A query string's parameters (no `?`), the twin of the wire's `query_fields`: one in `ints` that is a plain
    decimal integer becomes a number, anything else stays text for the field's own check to refuse. ValueError on a
    parameter named twice, or on more of them than any read takes."""
    params = parse_qs(query, keep_blank_values=True, max_num_fields=_QUERY_FIELDS_MAX)
    if any(len(values) != 1 for values in params.values()):
        raise ValueError("a parameter named twice")
    raw = {name: values[0] for name, values in params.items()}
    return {name: int(text) if name in ints and _QUERY_INT_RE.fullmatch(text) else text for name, text in raw.items()}


def read_request(query: str) -> MemoryRead:
    """A read from its query string (no `?`). Every parameter at most once; a key with a prefix, a limit or a cursor
    matches neither request and is refused, never guessed at."""
    try:
        raw = query_fields(query, ("limit", "before"))
    except ValueError:
        raise _invalid("a read names each parameter once: scope and key, or scope and at most prefix, limit and before") from None
    names = set(raw)
    if "scope" not in names or not (names <= _GET_PARAMS if "key" in names else names <= _LIST_PARAMS):
        raise _invalid("a read names scope and key, or scope and at most prefix, limit and before")
    scope = _scope_kind(raw["scope"])
    if "key" in raw:
        return MemoryRead(scope, key=_key(raw["key"]))
    return MemoryRead(
        scope,
        prefix=_prefix(raw.get("prefix", "")),
        limit=_int("limit", raw.get("limit", MEMORY_LIST_DEFAULT), 1, MEMORY_LIST_MAX),
        before=_int("before", raw["before"], 1, MEMORY_REV_MAX) if "before" in raw else None,
    )


def write_request(body: object) -> MemoryWrite:
    """A write from its parsed JSON body. The fields of its `op` and nothing else: an author, a scope id or a session
    name in the body is refused (module docstring § Requests are strict)."""
    if not isinstance(body, dict):
        raise _invalid("a write is a JSON object")
    op = body.get("op")
    if not (isinstance(op, str) and op in _WRITE_FIELDS):
        raise _invalid("op is set or rm")
    fields = _WRITE_FIELDS[op]
    extra = sorted(name for name in body if name not in fields)
    if extra:
        raise _invalid(f"a {op} carries only {', '.join(sorted(fields))}: not {', '.join(map(str, extra))[:200]}")
    missing = sorted(fields - set(body))
    if missing:
        raise _invalid(f"a {op} needs {', '.join(missing)}")
    scope, key = _scope_kind(body["scope"]), _key(body["key"])
    if op == "rm":
        return MemoryWrite(op, scope, key, _int("if_rev", body["if_rev"], 1, MEMORY_REV_MAX))
    issue = value_issue(body["value"])
    if issue is not None:
        raise _invalid(issue)
    return MemoryWrite(op, scope, key, _int("if_rev", body["if_rev"], 0, MEMORY_REV_MAX), body["value"])
