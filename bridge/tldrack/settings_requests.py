"""An agent asks for changes to the rack's settings; the operator applies some of them, or none.

ASKING CHANGES NOTHING. `POST /settings/request` stores what a session wants and why. The one door to a change is
`POST /settings/decide`, which takes the decision secret and an allowed Origin (`decision_secret.py`), as `/features` does. No
CLI verb, flag or header reaches it, there is no standing yes, and a request nobody decides ends by itself (`REQUEST_SECONDS`).

A REQUEST is one session's (its lineage, read from its pane, never from the body), and never edited: what the operator reads is
what they accept, by its id. A session has one open request. A new one takes its place, and the old id can then no longer be
decided. It holds the reason and, per line, the key, the value SEEN when it was asked and the value ASKED. Refused whole, with
nothing stored: an unknown key, a value the setting does not take, a read-only one, and one that is so already. A LEAD's
worker is told to ask its lead: the lead knows whether the run needs it, and one request reaches the operator, not nine.

THE CARD SPEAKS IN THE OWNERS' WORDS. A line is drawn from the catalogue at each read (`SettingsDesk.wire`): its title, what it
does, its cost, its marks and its value now. Only `reason` is the agent's: one plain line, cut (`plain_line`), drawn as text.

DECIDING. `accept` names lines of that request. The request is claimed first, in one transaction, so it is decided once
however often the press arrives. Then each accepted line runs its owner's save, in the order asked:
- its value now is not the one seen: `stale`, and nothing is done;
- the owner refused, or the value did not take: `failed`, with the owner's sentence. The next line still runs;
- a browser's setting: `page`. No bridge can write it. The page that pressed applies it and says how that went
  (`POST /settings/browser`, `results`). Only the browser that holds the value can accept such a line;
- a line that was not accepted: `declined`.
Every claimed line reads `unknown` until it has run, so a bridge that stops half way says that it does not know, and never
applies one twice. While they still run, a read says `applying`, so nobody takes such an `unknown` for the last word.
Nothing here restarts the bridge: `restart_due` says that one is due.

WHERE IT IS SEEN. `/snapshot` names the open requests (`open_rows`, from memory, so no pass asks the database) and the page reads
one when it is new. A session can be renamed while it waits, and its old name can go to another: `lineage` says whose a request
is, and `session` is what that lineage is called now, or was when it asked if it has ended. The log says who asked for which
keys, and what each decision changed. Never the reason.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from threading import RLock
from time import time
from types import MappingProxyType
from typing import Any
from urllib.parse import parse_qs

from tldrack.features import RESTART
from tldrack.rack_db import RackDb
from tldrack.settings_catalogue import (
    CLIENT_RE,
    BrowserReports,
    Setting,
    SettingRefused,
    Value,
    in_tab_order,
    plain_line,
    shown,
    unknown_key_among,
)

SETTINGS_ROUTE = "/settings"
SETTINGS_REQUESTS_ROUTE = "/settings/requests"
SETTINGS_REQUEST_ROUTE = "/settings/request"
SETTINGS_WITHDRAW_ROUTE = "/settings/withdraw"
SETTINGS_DECIDE_ROUTE = "/settings/decide"
SETTINGS_BROWSER_ROUTE = "/settings/browser"
#: Behind the decision secret.
OPERATOR_ROUTES = frozenset({SETTINGS_DECIDE_ROUTE, SETTINGS_BROWSER_ROUTE})
SETTINGS_BODY_MAX_BYTES = 256 * 1024

#: Bounds and words: owned with the wire by `schemas/src/settings.ts` — see the note there; tests/twins.test.ts pins them.
REQUEST_LINES_MAX = 40
REQUEST_REASON_MAX = 300
REQUEST_SECONDS = 86400
REQUEST_STATES = ("open", "replaced", "withdrawn", "expired", "dismissed", "decided")
LINE_OUTCOMES = ("applied", "stale", "failed", "declined", "page", "unknown")
SETTING_REFUSALS: Mapping[str, int] = MappingProxyType(
    {"invalid": 400, "no_writer": 403, "worker": 403, "not_operator": 403, "not_open": 409, "other_browser": 409}
)
#: Closed requests are kept this long, for `status`.
KEPT_SECONDS = 30 * 86400
#: How long the page has to say how a browser's line went.
PAGE_SECONDS = 300
NOTE_MAX = 300

NOTHING_CHANGED = "Nothing has changed. Only the operator can apply this, on the rack's page."
#: What a refusal of an operator's route may add (decision_secret.py): asking changes nothing.
ASK_INSTEAD = "an agent may ask for a change with `tldrack settings request KEY=VALUE --why REASON`, which changes nothing"


class RequestRefused(Exception):
    def __init__(self, code: str, message: str, **more: Any) -> None:
        super().__init__(message)
        self.code, self.status, self.more = code, SETTING_REFUSALS[code], more

    def reply(self) -> dict[str, Any]:
        return {"ok": False, "code": self.code, "error": str(self), "note": NOTHING_CHANGED, **self.more}


@dataclass(frozen=True)
class Asker:
    lineage: str
    session: str


@dataclass(frozen=True)
class Line:
    key: str
    seen: Value
    asked: Value
    #: The browser whose value was seen, for a browser's setting.
    client: str | None = None
    outcome: str | None = None
    note: str | None = None


@dataclass(frozen=True)
class SettingsRequest:
    id: str
    lineage: str
    session: str
    reason: str
    lines: tuple[Line, ...]
    created_at: float
    expires_at: float
    state: str
    closed_at: float | None


def _request(row: sqlite3.Row) -> SettingsRequest:
    fields = {name: row[name] for name in SettingsRequest.__dataclass_fields__ if name != "lines"}
    return SettingsRequest(**fields, lines=tuple(Line(**line) for line in json.loads(row["lines"])))


def _lines(lines: tuple[Line, ...]) -> str:
    return json.dumps([vars(line) for line in lines], ensure_ascii=False)


class SettingsRequestStore:
    """The requests, in `rack.sqlite`. One open one per lineage: its index holds that."""

    def __init__(self, db: RackDb, clock: Callable[[], float] = time) -> None:
        self._db, self._clock = db, clock
        self._lock = RLock()
        self._open: list[SettingsRequest] | None = None

    def file(self, asker: Asker, reason: str, lines: tuple[Line, ...]) -> tuple[SettingsRequest, str | None]:
        """The stored request, and the id of the one it took the place of."""
        now = self._clock()
        made = SettingsRequest(
            id=f"S-{secrets.token_hex(5)}",
            lineage=asker.lineage,
            session=asker.session,
            reason=reason,
            lines=lines,
            created_at=now,
            expires_at=now + REQUEST_SECONDS,
            state="open",
            closed_at=None,
        )
        with self._lock, self._db.write() as conn:
            self._expire(conn, now)
            conn.execute("DELETE FROM settings_requests WHERE state <> 'open' AND closed_at < ?", (now - KEPT_SECONDS,))
            held = conn.execute("SELECT id FROM settings_requests WHERE lineage = ? AND state = 'open'", (asker.lineage,))
            replaced = next((row["id"] for row in held.fetchall()), None)
            conn.execute(
                "UPDATE settings_requests SET state = 'replaced', closed_at = ? WHERE lineage = ? AND state = 'open'",
                (now, asker.lineage),
            )
            row = {**vars(made), "lines": _lines(lines)}
            names = ", ".join(row)
            conn.execute(f"INSERT INTO settings_requests ({names}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
            self._open = None
        return made, replaced

    def _expire(self, conn: sqlite3.Connection, now: float) -> None:
        conn.execute(
            "UPDATE settings_requests SET state = 'expired', closed_at = expires_at WHERE state = 'open' AND expires_at <= ?",
            (now,),
        )

    def get(self, request: str) -> SettingsRequest | None:
        with self._db.read() as conn:
            row = conn.execute("SELECT * FROM settings_requests WHERE id = ?", (request,)).fetchone()
        return self._as_of_now(_request(row)) if row is not None else None

    def _as_of_now(self, held: SettingsRequest) -> SettingsRequest:
        if held.state == "open" and held.expires_at <= self._clock():
            return replace(held, state="expired", closed_at=held.expires_at)
        return held

    def open(self) -> list[SettingsRequest]:
        """The open ones, oldest first. From memory once read: only this process writes them."""
        with self._lock:
            if self._open is None:
                with self._db.read() as conn:
                    rows = conn.execute(
                        "SELECT * FROM settings_requests WHERE state = 'open' ORDER BY created_at, rowid"
                    ).fetchall()
                self._open = [_request(row) for row in rows]
            now = self._clock()
            return [held for held in self._open if held.expires_at > now]

    def close(self, request: str, state: str, lines: tuple[Line, ...] | None = None, *, lineage: str | None = None) -> bool:
        """Move an open request to `state`, once. False when it was not open, or not this lineage's."""
        now = self._clock()
        with self._lock, self._db.write() as conn:
            self._expire(conn, now)
            moved = conn.execute(
                "UPDATE settings_requests SET state = ?, closed_at = ?, lines = COALESCE(?, lines)"
                " WHERE id = ? AND state = 'open' AND lineage = COALESCE(?, lineage)",
                (state, now, _lines(lines) if lines is not None else None, request, lineage),
            ).rowcount
            self._open = None
        return moved == 1

    def settle(self, request: str, key: str, outcome: str, note: str | None, *, page_of: str | None = None) -> bool:
        """What became of one line of a decided request. With `page_of`, only of a line that waits for that browser."""
        with self._lock, self._db.write() as conn:
            row = conn.execute("SELECT * FROM settings_requests WHERE id = ? AND state = 'decided'", (request,)).fetchone()
            if row is None:
                return False
            lines = list(_request(row).lines)
            for index, line in enumerate(lines):
                if line.key == key and (page_of is None or (line.outcome == "page" and line.client == page_of)):
                    lines[index] = replace(line, outcome=outcome, note=note)
                    conn.execute("UPDATE settings_requests SET lines = ? WHERE id = ?", (_lines(tuple(lines)), request))
                    return True
        return False


class SettingsDesk:
    """What each `/settings` route answers. `main.py` reads who asks and holds the guards."""

    def __init__(
        self,
        *,
        entries: Callable[[], list[Setting]],
        store: SettingsRequestStore,
        reports: BrowserReports,
        log: Callable[[str], None],
        changed: Callable[[], None],
        live: Callable[[], Mapping[str, str] | None],
        process: str,
        clock: Callable[[], float] = time,
    ) -> None:
        self._entries, self._store, self._reports = entries, store, reports
        self._log, self._changed, self._clock = log, changed, clock
        #: The live sessions by the id of their lineage. None when tmux cannot be read.
        self._live = live
        #: This process, as a page tells it from the next one, which holds no report of its browser.
        self._process = process
        #: Counts each start and each end of a decision's lines: odd while they run.
        self._runs = 0
        #: One decision at a time: a value is compared and set with no other decision between.
        self._deciding = RLock()

    def settings(self) -> list[Setting]:
        return in_tab_order([*self._entries(), *self._reports.entries()])

    # ── reads ──

    def catalogue(self) -> dict[str, Any]:
        """GET /settings"""
        browsers = [{"client": said.client, "device": said.device, "at": said.at} for said in self._reports.all()]
        return {"settings": [setting.wire() for setting in self.settings()], "browsers": browsers}

    def read(self, query: str) -> dict[str, Any]:
        """GET /settings/requests: the open ones. `?id=`: that one, whatever became of it, or null."""
        asked = parse_qs(query, keep_blank_values=True)
        if set(asked) - {"id"} or len(asked.get("id", [])) > 1:
            raise RequestRefused("invalid", "the query takes one `id` and nothing else")
        now = {setting.key: setting for setting in self.settings()}
        if "id" in asked:
            return {"request": self._now(asked["id"][0], now)}
        held_open = self._store.open()
        live = (self._live() if held_open else None) or {}
        return {"requests": [self.wire(held, now, live) for held in held_open], "process": self._process}

    def open_rows(self, rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """What `/snapshot` carries of the open requests. None while the database cannot be read: a pass never fails for it.
        `rows`: the pass's sessions."""
        try:
            held_open = self._store.open()
        except sqlite3.Error:
            return []
        if not held_open:
            return []
        live = {
            row["lineage"]["id"]: row["session"]
            for row in rows
            if row.get("live") and row.get("lineage") and not row.get("exited")
        }
        return [
            {
                "id": held.id,
                "session": live.get(held.lineage, held.session),
                "lineage": held.lineage,
                "lines": len(held.lines),
                "created_at": held.created_at,
            }
            for held in held_open
        ]

    def wire(
        self, held: SettingsRequest, now: Mapping[str, Setting], live: Mapping[str, str], *, running: bool = False
    ) -> dict[str, Any]:
        """`settings_request_schema`. `running`: lines were being applied when `held` was read."""
        lines = [self._line(held, line, now.get(line.key)) for line in held.lines]
        due = any(line["outcome"] == "applied" and line["applies"] == RESTART and line["pending"] for line in lines)
        applying = running and any(line["outcome"] == "unknown" and line["note"] is None for line in lines)
        settled = held.state != "open" and not applying and not any(line["outcome"] == "page" for line in lines)
        return {
            "id": held.id,
            "session": live.get(held.lineage, held.session),
            "lineage": held.lineage,
            "reason": held.reason,
            "state": held.state,
            "created_at": held.created_at,
            "expires_at": held.expires_at,
            "closed_at": held.closed_at,
            "lines": lines,
            "applying": applying,
            "settled": settled,
            "restart_due": due,
        }

    def _line(self, held: SettingsRequest, line: Line, setting: Setting | None) -> dict[str, Any]:
        outcome, note = line.outcome, line.note
        if outcome == "page" and self._clock() - (held.closed_at or 0) > PAGE_SECONDS:
            outcome, note = "unknown", "its browser did not say how it went"
        report = self._reports.of(line.client) if line.client is not None else None
        # A browser's value is that browser's: another one's entry says nothing of it.
        if setting is not None and setting.client != line.client:
            setting = next((said for said in report.settings if said.key == line.key), None) if report is not None else None
        return {
            "key": line.key,
            "seen": line.seen,
            "asked": line.asked,
            "gone": setting is None,
            "now": setting.value if setting is not None else None,
            "title": setting.title if setting is not None else line.key,
            "does": setting.does if setting is not None else None,
            "cost": setting.cost if setting is not None else None,
            "marks": list(setting.marks_for(line.asked)) if setting is not None else [],
            "applies": setting.applies if setting is not None else None,
            "pending": setting.pending if setting is not None else False,
            "scope": "browser" if line.client is not None else "bridge",
            "client": line.client,
            "device": report.device if report is not None else None,
            "outcome": outcome,
            "note": note,
        }

    # ── a session's ──

    def file(self, asker: Asker | None, worker: bool, body: Mapping[str, Any]) -> dict[str, Any]:
        """POST /settings/request {lines: [{key, value}], reason}"""
        asker = _known(asker)
        if worker:
            raise RequestRefused(
                "worker",
                "a LEAD's worker does not ask the operator for settings: ask your lead, with `tldrack lead ask`, and it can file"
                " the request",
            )
        rows, reason = body.get("lines"), body.get("reason")
        if set(body) != {"lines", "reason"} or not isinstance(rows, list) or not isinstance(reason, str):
            raise RequestRefused("invalid", "send lines and a reason, and nothing else")
        reason = plain_line(reason, REQUEST_REASON_MAX)
        if not reason:
            raise RequestRefused("invalid", "say why: the operator reads it beside the change")
        if not 1 <= len(rows) <= REQUEST_LINES_MAX:
            raise RequestRefused("invalid", f"a request has 1 to {REQUEST_LINES_MAX} lines")
        settings = self.settings()
        lines = tuple(self._asked(row, settings) for row in rows)
        if len({line.key for line in lines}) != len(lines):
            raise RequestRefused("invalid", "a key is there twice")
        made, replaced = self._store.file(asker, reason, lines)
        self._log(f"  settings: {asker.session} asks for {', '.join(line.key for line in lines)} ({made.id}); nothing changed")
        self._changed()
        now = {setting.key: setting for setting in settings}
        return {"ok": True, "request": self.wire(made, now, {}), "replaced": replaced, "note": NOTHING_CHANGED}

    @staticmethod
    def _asked(row: object, settings: list[Setting]) -> Line:
        if not isinstance(row, dict) or set(row) != {"key", "value"} or not isinstance(row["key"], str):
            raise RequestRefused("invalid", "a line has a key and a value, and nothing else")
        setting = next((found for found in settings if found.key == row["key"]), None)
        if setting is None:
            raise RequestRefused("invalid", unknown_key_among(row["key"], {known.key: known.title for known in settings}))
        try:
            asked = setting.parse(row["value"])
        except SettingRefused as exc:
            raise RequestRefused("invalid", str(exc)) from exc
        if asked == setting.value:
            raise RequestRefused("invalid", f"{setting.key} is {shown(asked)} already")
        return Line(setting.key, setting.value, asked, setting.client)

    def withdraw(self, asker: Asker | None, body: Mapping[str, Any]) -> dict[str, Any]:
        """POST /settings/withdraw {id}: the session's own open request."""
        asker, request = _known(asker), _id_of(body, {"id"})
        held = self._store.get(request)
        if held is None or held.lineage != asker.lineage:
            raise RequestRefused("invalid", "this session has no request with that id")
        if not self._store.close(request, "withdrawn", lineage=asker.lineage):
            raise self._closed(request)
        self._log(f"  settings: {asker.session} took back {request}; nothing changed")
        self._changed()
        return {"ok": True, "request": self._now(request), "note": "Nothing was changed."}

    # ── the operator's ──

    def decide(self, body: Mapping[str, Any], headers: Mapping[str, str]) -> dict[str, Any]:
        """POST /settings/decide {id, accept: [key, …], client?} or {id, dismiss: true}. `headers`: the operator's request's,
        for a plugin that checks a press itself."""
        if "dismiss" in body:
            request = _id_of(body, {"id", "dismiss"})
            if body["dismiss"] is not True:
                raise RequestRefused("invalid", "dismiss is true or absent")
            if not self._store.close(request, "dismissed"):
                raise self._closed(request)
            self._log(f"  settings: {request} dismissed; nothing changed")
            self._changed()
            return {"ok": True, "request": self._now(request)}
        request, accept, client = _id_of(body, {"id", "accept"}, {"client"}), body.get("accept"), body.get("client")
        if not isinstance(accept, list) or not accept or not all(isinstance(key, str) for key in accept):
            raise RequestRefused("invalid", "accept is a list of the request's keys, or send dismiss")
        with self._deciding:
            held = self._store.get(request)
            if held is None or held.state != "open":
                raise self._closed(request)
            keys = {line.key for line in held.lines}
            if len(set(accept)) != len(accept) or not set(accept) <= keys:
                raise RequestRefused("invalid", "accept names a line that this request does not have, or one twice")
            elsewhere = next((line for line in held.lines if line.key in accept and line.client not in (None, client)), None)
            if elsewhere is not None:
                said = self._reports.of(elsewhere.client or "")
                where = said.device if said is not None else "the browser it was asked of"
                raise RequestRefused(
                    "other_browser", f"{elsewhere.key} is a setting of {where}: decide it there, or leave it out"
                )
            claimed = tuple(replace(line, outcome="unknown" if line.key in accept else "declined") for line in held.lines)
            self._runs += 1
            try:
                if not self._store.close(request, "decided", claimed):
                    raise self._closed(request)
                for line in held.lines:
                    if line.key in accept:
                        outcome, note = self._apply(line, headers)
                        self._store.settle(request, line.key, outcome, note)
                        self._say(held, line, outcome, note)
            finally:
                self._runs += 1
                self._changed()
        return {"ok": True, "request": self._now(request)}

    def _apply(self, line: Line, headers: Mapping[str, str]) -> tuple[str, str | None]:
        """One accepted line: `(outcome, note)`. A fault of an owner is that line's, and never the next one's."""
        try:
            if line.client is not None:
                report = self._reports.of(line.client)
                settings = list(report.settings) if report is not None else []
            else:
                settings = self._entries()
            setting = next((found for found in settings if found.key == line.key), None)
            if setting is None:
                return "failed", "this setting is not there any more"
            if setting.value != line.seen:
                return "stale", f"it was {shown(line.seen)} when asked and is {shown(setting.value)} now"
            asked = setting.parse(line.asked)
            if line.client is not None:
                return "page", None
            setting.apply(asked, headers)
            after = next((found for found in self._entries() if found.key == line.key), None)
            if after is None or after.value != asked:
                return "failed", "it was saved and did not take"
        except ValueError as exc:  # an owner's refusal (SettingRefused is one)
            return "failed", plain_line(str(exc), NOTE_MAX)
        except Exception as exc:  # see the docstring
            self._log(f"  settings: {line.key} could not be set ({type(exc).__name__})")
            return "failed", "the bridge could not set it"
        return "applied", None

    def _say(self, held: SettingsRequest, line: Line, outcome: str, note: str | None) -> None:
        moved = f"{shown(line.seen)} → {shown(line.asked)}"
        why = f": {note}" if note else ""
        self._log(f"  settings: {line.key} {moved} {outcome}{why} ({held.id}, asked by {held.session})")

    def browser(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """POST /settings/browser {op: report, client, device, settings} or {op: results, client, id, results: [{key, ok,
        note?}]}: what one browser's settings are, and how its lines of a decided request went."""
        op = body.get("op")
        if op == "report":
            if set(body) != {"op", "client", "device", "settings"}:
                raise RequestRefused("invalid", "a report has a client, a device and settings, and nothing else")
            try:
                said = self._reports.take(body)
            except SettingRefused as exc:
                raise RequestRefused("invalid", str(exc)) from exc
            return {"ok": True, "settings": len(said.settings)}
        if op != "results":
            raise RequestRefused("invalid", "op is report or results")
        request, client, rows = _id_of(body, {"op", "id", "client", "results"}), body["client"], body["results"]
        if not isinstance(client, str) or not CLIENT_RE.fullmatch(client):
            raise RequestRefused("invalid", "client names the browser")
        if not isinstance(rows, list) or not 1 <= len(rows) <= REQUEST_LINES_MAX or not all(_is_result(row) for row in rows):
            raise RequestRefused("invalid", "each result has a key, ok, and perhaps a note")
        held = self._store.get(request)
        waiting = {line.key for line in held.lines if line.outcome == "page" and line.client == client} if held else set()
        if held is None or not {row["key"] for row in rows} <= waiting:
            raise RequestRefused("invalid", "that request has no such line waiting for this browser")
        for row in rows:
            outcome = "applied" if row["ok"] else "failed"
            note = plain_line(row.get("note") or "", NOTE_MAX) or None
            line = next(line for line in held.lines if line.key == row["key"])
            if self._store.settle(request, row["key"], outcome, note, page_of=client):
                self._say(held, line, outcome, note)
        self._changed()
        return {"ok": True, "request": self._now(request)}

    def _now(self, request: str, now: Mapping[str, Setting] | None = None) -> dict[str, Any] | None:
        now = now if now is not None else {setting.key: setting for setting in self.settings()}
        live = self._live() or {}
        before = self._runs
        held = self._store.get(request)
        # An end between the two reads counts as running: the page then asks once more, and never keeps a half-done answer.
        running = before % 2 == 1 or self._runs != before
        return self.wire(held, now, live, running=running) if held is not None else None

    def _closed(self, request: str) -> RequestRefused:
        held = self._store.get(request)
        if held is None:
            return RequestRefused("invalid", "no request has that id")
        return RequestRefused("not_open", f"{request} is not open any more: it is {held.state}", state=held.state)


def _is_result(row: object) -> bool:
    return (
        isinstance(row, dict)
        and {"key", "ok"} <= set(row) <= {"key", "ok", "note"}
        and isinstance(row["key"], str)
        and isinstance(row["ok"], bool)
        and isinstance(row.get("note"), str | None)
    )


def _known(asker: Asker | None) -> Asker:
    if asker is None:
        raise RequestRefused("no_writer", "a request comes from a rack session's own pane (X-VC-Pane)")
    return asker


def _id_of(body: Mapping[str, Any], names: set[str], perhaps: set[str] | None = None) -> str:
    if not names <= set(body) <= names | (perhaps or set()) or not isinstance(body["id"], str):
        raise RequestRefused("invalid", f"send {' and '.join(sorted(names))}, and nothing else")
    return body["id"]
