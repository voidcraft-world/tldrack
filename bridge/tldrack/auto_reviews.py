"""Automatic reviews: one review of each pull request the rack's sessions open, while the operator has them on.

THE WIRE is `schemas/src/reviews.ts` § Automatic reviews. The table is `_SCHEMA_V48` of `rack_db.py`, whose triggers hold what
must be true whatever this file does. The switch is `features.py` `auto_reviews`: on is RUNNING, off is PAUSED, and `POST
/features` is the only way to turn it. This file decides when one starts and whether. It sends nothing by itself:
`ReviewService.start_for_run` is the one way to a reviewer, and its launch asks the switch, the login and the plan once more.

ONE PER PULL REQUEST, by the repository in lower case and the number. Never by the commit: a push would buy another review. It is
reviewed at the head it has when its turn comes, and the report says so once that is older work. A repository can be renamed
meanwhile: a row of the same number, opened at the same moment, under another name is the same pull request when GitHub says that
the two names are one repository.

NO BACKLOG. Only a pull request opened after `since` counts, by GitHub's own time. `since` moves when they are switched on, and
never at a restart, or what was opened during one would be missed. Switched off, what waits is let go. One that waited MAX_AGE
since it was opened, or since it was last seen as a draft, is `too_old`: a row's `at` is that moment while it waits.

HOW A NEW ONE IS FOUND. No hook says "the pull request now exists", and a conversation that names one may only have read it. So:

- THE CONVERSATION. A tool call that opens one (`pr_ask.opens_pr`, a subagent's too) arms its session. The address comes back in
  the call's result, which the transcript or the rollout has a moment later (`PullReviews.opened`, `made`). A call whose result is
  written nowhere, as an MCP tool's, leaves a link: that counts only when GitHub says it was opened at that very moment. Each call
  is followed to a pull request of its own: a second one often begins before the first one's address was read, and one that was
  opened before the call, and missed, is not the call's.
- THE WORKTREE PLUGIN (`worked_pulls`): what the task-group runner opened for a worker, what the PR button did, and what GitHub's
  list has on the branch of a worktree. The list is looked at after something moved, never by a clock: a turn ended, or a call
  was armed. SHIP's branches are nobody's work.

WHOSE IT IS, in this order: the conversation that made it, the worker of the group's record, the live session that works in the
worktree of its branch. With nobody, nothing is stored, and it is asked again when something moves.

A SEAT is a copy of what joins a session to its evidence (its row, its conversation, where its transcript is). It is taken when the
pull request is found, because a session may close long before its turn: LEAD closes a worker as it lands. The transcript, the
commits and the main checkout stay, and with the seat they are found again. The row keeps it over a restart: the names and the
places, and no word of the conversation, which is read again from its file (`seat_from`). The rung's triggers drop it.

THE ORDER OF A PASS, cheapest first. Own attempts that ended before they were sent wait again, TRIES_MAX times. What is too old, or
over the limit of the day, is skipped for good: a queue for tomorrow would be reviews of merged work. Then one start at most, and
only while no other review runs, the store has room (STORE_SHARE of it: a press always finds some), the last ones brought reports,
and the plan has room (STOPS, far below the limit of a press). A LEAD step that the operator gave a review waits for that one: as
long as its worker is at it, and LEAD_SECONDS from the delivery on.

WHAT A DAY COUNTS is what was sent, from local midnight: in the transaction that writes `sent_at`, so that no two can pass the
limit together, and an attempt that ends unsent costs nothing. A sent one is never sent again, whatever became of it.

FAILING. FAILED_MAX sent in a row with no report stop every start until the operator switches off and on again, and so does one
that was not the plan's to pay for, at once (`billed`).

A RESTART THAT WAITS. A sent review holds a restart of the bridge, as a busy plugin does (`ReviewService.busy_reasons`), or its
report would be lost and paid for. So nothing starts here while `restart_held` says that one is to have room, and the view says
`restart`. How long that is, a quarter of an hour at most: owned by `update.py` — see the note there.

A LOOK WITH NOTHING TO DO reads the stores and what the plugin holds: no git, no GitHub, no sandbox and no snapshot. The title of a
pull request is on `GET /reviews/auto` alone. No line of the log has it.
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from functools import partial
from typing import Any, NamedTuple, Protocol, cast

from tldrack.lead.merge import repo_of
from tldrack.lead.reviews import Cover
from tldrack.pr_ask import opens_pr
from tldrack.rack_db import RackDb
from tldrack.review_evidence import EvidenceRefused, ReviewSources, one_line, scrub
from tldrack.review_pulls import Pull, PullReviews, PullUnread
from tldrack.review_service import ReviewService, RunAudit
from tldrack.review_store import REVIEW_STORE_MAX, REVIEW_STORE_MAX_BYTES, ReviewStatus, find_audit
from tldrack.review_wire import (
    REVIEW_AUTO_DAYS,
    REVIEW_AUTO_FEATURE,
    REVIEW_AUTO_LIMIT_DEFAULT,
    REVIEW_AUTO_LIMIT_MAX,
    REVIEW_AUTO_NEEDS,
    REVIEW_AUTO_RECENT_MAX,
    REVIEW_AUTO_REPO_RE,
    AutoDay,
    AutoNow,
    AutoRow,
    ReviewRefused,
)
from tldrack.reviewer import DEFAULT_REVIEW_MODEL
from tldrack.session_engine import TICK_SECONDS, SessionEngine
from tldrack.session_lineage import clean_lineage
from tldrack.transcript import MAX_READ_BYTES, TranscriptTracker, normalize_transcript_path

Json = dict[str, Any]
Key = tuple[str, int]

#: How full the plan may be: the rest of it is for the operator's own work.
STOPS: Mapping[str, float] = {"five_hour": 0.70, "seven_day": 0.80}
#: Attempts that ended before they were sent, of one pull request.
TRIES_MAX = 3
MAX_AGE_SECONDS = 2 * 60 * 60.0
#: They start only while the review store is less full than this, whoever asked for the audits in it: counted by their own alone,
#: they could fill the rest, and a press would find no room. No audit is ever removed, so once it is reached they stay stopped.
STORE_SHARE = 0.75
FAILED_MAX = 3
#: Ends of a sent review that say it may have been billed past the plan.
_BILLED = ("not_subscription", "plan_window")

#: How long a refusal of the capability stands before it is read again, and how long a yes does.
LOOK_AGAIN_SECONDS = 300.0
ROOM_SECONDS = 60.0
#: How long a call that opens a pull request is followed, and how often while it is.
ARM_SECONDS = 15 * 60.0
ARMED_TICK_SECONDS = 3.0
#: A linked pull request is the armed call's own when it was opened this close to it.
LINK_BEFORE_SECONDS, LINK_AFTER_SECONDS = 30.0, 120.0
#: After something moved the plugin is asked to look at GitHub's list, and again until its own watch had a turn (60 s).
WATCH_SECONDS, WATCH_EVERY_SECONDS = 100.0, 35.0
#: How long GitHub or the commits may be missing before the pull request is given up, and the pauses between.
EVIDENCE_SECONDS = 30 * 60.0
AGAIN_SECONDS, AGAIN_MAX_SECONDS = 30.0, 600.0
DRAFT_SECONDS, DRAFT_MAX_SECONDS = 120.0, 30 * 60.0
#: How long the review of a LEAD step is waited for once its work was delivered.
LEAD_SECONDS = 30 * 60.0
SEAT_SECONDS = MAX_AGE_SECONDS + EVIDENCE_SECONDS

#: The limit as the settings catalogue has it (`settings_catalogue.py`).
SETTING_KEY = "auto_review_limit"
SETTING_TITLE = "Automatic reviews a day"
SETTING_DOES = (
    "The most automatic reviews the rack sends in one day, from midnight on this machine. A pull request opened once it is used up "
    "gets none, and REVIEW on a session works as before."
)
SETTING_COST = (
    "Each is one call to Anthropic on your own Claude login: it counts against your plan, at most 2.00 USD at list price."
)

TITLE_MAX = 200
#: The branches of SHIP, many changes of many sessions: owned by `plugins/worktree/worktree/ship.py` — see the note there.
SHIP_PREFIX = "ship/"
_ACTIVE = "('reserved', 'running')"
#: Prose and pictures: what no reviewer of code has a claim about.
_PROSE_RE = re.compile(
    r"(?:\.(?:md|mdx|rst|txt|png|jpe?g|gif|webp|avif|svg|ico|bmp)|(?:^|/)(?:LICEN[CS]E|NOTICE|COPYING|AUTHORS))$", re.IGNORECASE
)
#: Text that a tool reads: a dependency, a build.
_NO_PROSE_RE = re.compile(
    r"(?:^|/)(?:[^/]*(?:requirements|constraints)[^/]*\.txt|requirements/[^/]+\.txt|CMakeLists\.txt)$", re.IGNORECASE
)


def prose_only(files: Sequence[str]) -> bool:
    """Is every changed file prose or a picture? Nothing changed is no yes."""
    return bool(files) and all(_PROSE_RE.search(path) and not _NO_PROSE_RE.search(path) for path in files)


def midnight(now: float, days_ago: int = 0) -> float:
    """The start of a local day. By the date, for a day has not always 24 hours."""
    day = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    return (day - timedelta(days=days_ago)).timestamp()


def key_of(url: object) -> Key | None:
    """A pull request's key, by its address, or None for anything else."""
    named = repo_of(url) if isinstance(url, str) else None
    if named is None or not REVIEW_AUTO_REPO_RE.fullmatch(named[0].lower()):
        return None
    return named[0].lower(), int(named[1])


# ── What is stored ────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class AutoPull:
    """A pull request that waits."""

    seq: int
    repo: str
    number: int
    url: str
    lineage: str
    opened_at: float
    seen_at: float
    tries: int
    at: float
    #: As `Seat.stored` wrote it.
    seat: str | None = None

    @property
    def key(self) -> Key:
        return self.repo, self.number

    @property
    def drafted(self) -> bool:
        """Was it a draft when it was last looked at? Its time began anew with each look."""
        return self.at > self.opened_at


class _Covered(Exception):
    """A press or a LEAD run has a review of it: `reason` is the skip word."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _had(review: ReviewStatus) -> str:
    """Somebody's review of a pull request, as the reason it gets no other. A cancel is the operator's no, and no review."""
    return "cancelled" if review.reason == "cancelled" else "reviewed"


class _NotNow(Exception):
    """Something moved before the audit was made: the next pass reads it."""


@dataclass(frozen=True)
class AutoReviewStore:
    """The rows, the switch's moment and the limit, in rack.sqlite. What a bound row came to is its audit's to say."""

    db: RackDb
    clock: Callable[[], float] = time.time

    # ── The switch and the limit ──

    def since(self) -> float | None:
        with self.db.read() as conn:
            return self._since(conn)

    @staticmethod
    def _since(conn: sqlite3.Connection) -> float | None:
        row = conn.execute("SELECT since FROM auto_review_switch").fetchone()
        return row["since"] if row is not None else None

    def switched(self, on: bool, at: float | None = None) -> bool:
        """Note the switch as it stands since `at`, or now, and whether that is news. A restart is none."""
        if (self.since() is not None) == on:
            return False
        with self.db.write() as conn:
            if (self._since(conn) is not None) == on:
                return False
            now = self.clock() if at is None else at
            sql = (
                "INSERT INTO auto_review_switch (one, since) VALUES (1, ?) ON CONFLICT (one) DO UPDATE SET since = excluded.since"
            )
            conn.execute(sql, (now if on else None,))
            if not on:  # a later `since` would let none of them through
                conn.execute(
                    "UPDATE auto_reviews SET state = 'skipped', reason = 'too_old', at = ? WHERE state = 'waiting'", (now,)
                )
        return True

    def limit(self) -> int:
        with self.db.read() as conn:
            return self._limit(conn)

    @staticmethod
    def _limit(conn: sqlite3.Connection) -> int:
        row = conn.execute("SELECT a_day FROM auto_review_limit").fetchone()
        return row["a_day"] if row is not None else REVIEW_AUTO_LIMIT_DEFAULT

    def set_limit(self, limit: int) -> int:
        with self.db.write() as conn:
            sql = (
                "INSERT INTO auto_review_limit (one, a_day) VALUES (1, ?) ON CONFLICT (one) DO UPDATE SET a_day = excluded.a_day"
            )
            conn.execute(sql, (limit,))
            return self._limit(conn)

    # ── The rows ──

    def has(self, key: Key) -> bool:
        with self.db.read() as conn:
            return conn.execute("SELECT 1 FROM auto_reviews WHERE repo = ? AND number = ?", key).fetchone() is not None

    def under_another_name(self, key: Key, opened_at: float) -> list[str]:
        """The links of the rows that can be this pull request, from before its repository was renamed."""
        sql = "SELECT url FROM auto_reviews WHERE number = ? AND opened_at = ? AND repo <> ?"
        with self.db.read() as conn:
            return [row["url"] for row in conn.execute(sql, (key[1], opened_at, key[0]))]

    def links(self, lineage: str) -> list[str]:
        """The pull requests stored as a session's."""
        with self.db.read() as conn:
            return [row["url"] for row in conn.execute("SELECT url FROM auto_reviews WHERE lineage = ?", (lineage,))]

    def add(
        self, key: Key, url: str, title: str, lineage: str, opened_at: float, *, draft: bool, seat: str | None = None
    ) -> bool:
        """A new pull request, once. Whether it is stored by this: not while they are off, and not from before."""
        now = self.clock()
        shown = one_line(scrub(title), TITLE_MAX) or f"Pull request {key[1]}"
        with self.db.write() as conn:
            since = self._since(conn)
            if since is None or opened_at <= since:
                return False
            return (
                conn.execute(
                    "INSERT INTO auto_reviews (repo, number, url, title, lineage, opened_at, seen_at, state, at, seat)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, 'waiting', ?, ?) ON CONFLICT (repo, number) DO NOTHING",
                    (*key, url, shown, lineage, opened_at, now, max(now, opened_at + 1) if draft else opened_at, seat),
                ).rowcount
                == 1
            )

    def waiting(self) -> list[AutoPull]:
        """The oldest first."""
        names = "seq, repo, number, url, lineage, opened_at, seen_at, tries, at, seat"
        with self.db.read() as conn:
            return [
                AutoPull(**dict(row))
                for row in conn.execute(f"SELECT {names} FROM auto_reviews WHERE state = 'waiting' ORDER BY seq")
            ]

    def keep_seat(self, pull: AutoPull, seat: str) -> None:
        with self.db.write() as conn:
            conn.execute("UPDATE auto_reviews SET seat = ? WHERE seq = ? AND state = 'waiting'", (seat, pull.seq))

    def rename_seats(self, lineage: str, new: str) -> None:
        mine = "lineage = ? AND seat IS NOT NULL"
        with self.db.read() as conn:
            if conn.execute(f"SELECT 1 FROM auto_reviews WHERE {mine}", (lineage,)).fetchone() is None:
                return
        with self.db.write() as conn:
            conn.execute(f"UPDATE auto_reviews SET seat = json_set(seat, '$.session', ?) WHERE {mine}", (new, lineage))

    def still_draft(self, pull: AutoPull) -> None:
        with self.db.write() as conn:
            conn.execute("UPDATE auto_reviews SET at = ? WHERE seq = ? AND state = 'waiting'", (self.clock(), pull.seq))

    def skip(self, pull: AutoPull, reason: str) -> None:
        """It gets none, for good."""
        with self.db.write() as conn:
            conn.execute(
                "UPDATE auto_reviews SET state = 'skipped', reason = ?, at = ? WHERE seq = ? AND state = 'waiting'",
                (reason, self.clock(), pull.seq),
            )

    def settle(self) -> int:
        """Let every pull request whose attempt ended unsent wait again, or give it up at TRIES_MAX, and say how many there were.
        One from before `since`, or ended while they are off, is let go as what waited was (`switched`). A cancel is the
        operator's no, and stands."""
        unsent = (
            "SELECT a.seq, a.tries, a.opened_at FROM auto_reviews a JOIN review_audits r ON r.id = a.audit"
            f" WHERE a.state = 'bound' AND r.sent_at IS NULL AND r.state NOT IN {_ACTIVE} AND r.reason <> 'cancelled'"
        )
        with self.db.read() as conn:
            if conn.execute(unsent).fetchone() is None:
                return 0
        with self.db.write() as conn:
            rows, since, now = conn.execute(unsent).fetchall(), self._since(conn), self.clock()
            for row in rows:
                tries = row["tries"] + 1
                past = since is None or row["opened_at"] <= since
                reason = "too_old" if past else "gave_up" if tries >= TRIES_MAX else None
                conn.execute(
                    "UPDATE auto_reviews SET audit = NULL, tries = ?, state = ?, reason = ?, at = COALESCE(?, at) WHERE seq = ?",
                    (tries, "skipped" if reason else "waiting", reason, now if reason else None, row["seq"]),
                )
            return len(rows)

    # ── What holds every start ──

    def sent_today(self, conn: sqlite3.Connection) -> int:
        sql = "SELECT COUNT(*) FROM auto_reviews a JOIN review_audits r ON r.id = a.audit WHERE r.sent_at >= ?"
        return int(conn.execute(sql, (midnight(self.clock()),)).fetchone()[0])

    def holds(self) -> set[str]:
        """Of REVIEW_AUTO_WAITS, what is so now."""
        with self.db.read() as conn:
            conn.execute("BEGIN")  # one view of the file
            return self._holds(conn)

    def _holds(self, conn: sqlite3.Connection) -> set[str]:
        kept, used = conn.execute("SELECT COUNT(*), COALESCE(SUM(bytes), 0) FROM review_audits").fetchone()
        said = {
            "day_full": self.sent_today(conn) >= self._limit(conn),
            "busy": self._busy(conn),
            "store_full": kept >= REVIEW_STORE_MAX * STORE_SHARE or used >= REVIEW_STORE_MAX_BYTES * STORE_SHARE,
        }
        trouble = self._trouble(conn)
        return {name for name, so in said.items() if so} | ({trouble} if trouble is not None else set())

    @staticmethod
    def _busy(conn: sqlite3.Connection, but: str = "") -> bool:
        sql = f"SELECT 1 FROM review_audits WHERE state IN {_ACTIVE} AND id <> ?"
        return conn.execute(sql, (but,)).fetchone() is not None

    def _trouble(self, conn: sqlite3.Connection) -> str | None:
        """See FAILING: `billed`, `failing` or None. Counted since they were switched on. A cancel says nothing of the reviewer, and
        neither does `interrupted`: of a sent one only a bridge that stopped says that (`ReviewService._end_without`)."""
        since = self._since(conn)
        rows = conn.execute(
            "SELECT r.reason, r.counts IS NOT NULL AS reported FROM auto_reviews a JOIN review_audits r ON r.id = a.audit"
            " WHERE r.sent_at > ? AND r.ended_at IS NOT NULL AND COALESCE(r.reason, '') NOT IN ('cancelled', 'interrupted')"
            " ORDER BY r.seq DESC LIMIT ?",
            (since if since is not None else math.inf, FAILED_MAX),
        ).fetchall()
        if rows and rows[0]["reason"] in _BILLED:
            return "billed"
        return "failing" if len(rows) == FAILED_MAX and not any(row["reported"] for row in rows) else None

    # ── One start ──

    def reviewed(self, pull: AutoPull, head: str) -> str | None:
        """Why it gets none, where a press or a LEAD run has a review of this pull request, or of the same commit: `reviewed`, or
        `cancelled` when the operator cancelled every one. Own attempts that ended unsent are none."""
        sql = (
            f"SELECT r.id FROM review_audits r WHERE (r.sent_at IS NOT NULL OR r.state IN {_ACTIVE} OR r.reason = 'cancelled')"
            " AND (lower(r.pull) = lower(?) OR (r.revision = ? AND (r.scope IN ('pull_request', 'branch', 'commit')"
            " OR EXISTS (SELECT 1 FROM lead_reviews l WHERE l.audit = r.id))))"
            " ORDER BY r.reason IS 'cancelled' LIMIT 1"
        )
        with self.db.read() as conn:
            row = conn.execute(sql, (pull.url, head)).fetchone()
            found = find_audit(conn, row["id"]) if row is not None else None
        return _had(found) if found is not None else None

    def bind(self, conn: sqlite3.Connection, pull: AutoPull, audit: str, new: bool) -> None:
        """Tie a new audit to its row in the transaction that makes it, or raise, and then nothing was made. An audit that was
        there, and a next attempt after one that was sent or cancelled, are somebody else's review."""
        found = find_audit(conn, audit)
        if not new:
            raise _Covered(_had(found) if found is not None else "reviewed")
        before = find_audit(conn, found.rerun_of) if found is not None and found.rerun_of is not None else None
        if before is not None and (before.sent_at is not None or before.reason == "cancelled"):
            raise _Covered(_had(before))
        if self._since(conn) is None or self._busy(conn, but=audit) or self.sent_today(conn) >= self._limit(conn):
            raise _NotNow
        sql = "UPDATE auto_reviews SET state = 'bound', audit = ? WHERE seq = ? AND state = 'waiting'"
        if conn.execute(sql, (audit, pull.seq)).rowcount != 1:
            raise _NotNow

    def may_send(self, conn: sqlite3.Connection, pull: AutoPull, audit: str) -> bool:
        """Asked in the transaction that writes `sent_at`. Off and on again since it was bound, it is from before."""
        sql = "SELECT 1 FROM auto_reviews WHERE seq = ? AND audit = ? AND opened_at > (SELECT since FROM auto_review_switch)"
        mine = conn.execute(sql, (pull.seq, audit)).fetchone()
        return mine is not None and self.sent_today(conn) < self._limit(conn)

    # ── The view ──

    def shown(self) -> tuple[set[str], Json]:
        """What holds them, and the view's part that is stored: `limit`, `waiting`, `now`, `today`, `days`, `recent`."""
        with self.db.read() as conn:
            conn.execute("BEGIN")  # one view of the file: a row and its audit
            days = self._days(conn)
            waiting = conn.execute("SELECT COUNT(*) FROM auto_reviews WHERE state = 'waiting'").fetchone()[0]
            stored = {"limit": self._limit(conn), "waiting": waiting, "now": self._now(conn)}
            return self._holds(conn), {**stored, "today": days[-1], "days": days, "recent": self._recent(conn)}

    def _days(self, conn: sqlite3.Connection) -> list[AutoDay]:
        """The last REVIEW_AUTO_DAYS local days, by when each review was sent. One that did not say how long it took ran from there to
        its end. The time of one that was interrupted is not known: its end is written at the next start of a bridge."""
        now = self.clock()
        starts = [midnight(now, ago) for ago in range(REVIEW_AUTO_DAYS - 1, -1, -1)]
        sql = (
            "SELECT r.sent_at, r.ended_at IS NOT NULL AS over,"
            " CASE WHEN r.reason IS NOT 'interrupted' THEN r.ended_at - r.sent_at END AS took,"
            " json_extract(r.counts, '$.defects') AS bugs,"
            " json_extract(r.usage, '$.input_tokens') AS input_tokens, json_extract(r.usage, '$.output_tokens') AS output_tokens,"
            " json_extract(r.usage, '$.duration_ms') AS duration_ms, json_extract(r.usage, '$.list_usd') AS list_usd"
            " FROM auto_reviews a JOIN review_audits r ON r.id = a.audit WHERE r.sent_at >= ?"
        )
        sent = conn.execute(sql, (starts[0],)).fetchall()

        def time_of(row: sqlite3.Row) -> int:
            return row["duration_ms"] if row["duration_ms"] is not None else max(0, round((row["took"] or 0) * 1000))

        days: list[AutoDay] = []
        for start, end in zip(starts, [*starts[1:], math.inf], strict=True):
            rows = [row for row in sent if start <= row["sent_at"] < end]
            prices = [row["list_usd"] for row in rows if row["list_usd"] is not None]
            days.append(
                {
                    "day": datetime.fromtimestamp(start).date().isoformat(),
                    "reviews": len(rows),
                    "bugs": sum(row["bugs"] or 0 for row in rows),
                    "input_tokens": sum(row["input_tokens"] or 0 for row in rows),
                    "output_tokens": sum(row["output_tokens"] or 0 for row in rows),
                    "duration_ms": sum(time_of(row) for row in rows),
                    "list_usd": round(math.fsum(prices), 6) if prices or not rows else None,
                    "unknown": sum(bool(row["over"]) and row["list_usd"] is None for row in rows),
                }
            )
        return days

    @staticmethod
    def _now(conn: sqlite3.Connection) -> AutoNow | None:
        row = conn.execute(
            "SELECT a.repo, a.number, a.title, r.requested_at AS started_at, r.id AS review FROM auto_reviews a"
            f" JOIN review_audits r ON r.id = a.audit WHERE r.state IN {_ACTIVE} ORDER BY r.seq DESC LIMIT 1"
        ).fetchone()
        return cast(AutoNow, dict(row)) if row is not None else None

    @staticmethod
    def _recent(conn: sqlite3.Connection) -> list[AutoRow]:
        names = "repo, number, title, url, seen_at, state, reason, audit"
        rows = conn.execute(f"SELECT {names} FROM auto_reviews ORDER BY seq DESC LIMIT ?", (REVIEW_AUTO_RECENT_MAX,)).fetchall()
        shown: list[AutoRow] = []
        for row in rows:
            said = dict(row)
            audit = said.pop("audit")
            review = find_audit(conn, audit) if audit is not None else None
            said["state"] = "sent" if said["state"] == "bound" else said["state"]
            shown.append(cast(AutoRow, {**said, "review": review.wire() if review is not None else None}))
        return shown


# ── A session that may close ──────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Seat:
    """See A SEAT. `path` is the transcript, or a Codex session's rollout; None for a client whose conversation nobody reads."""

    row: Mapping[str, Any]
    lineage: str
    conversation: str
    path: str | None
    opening: dict | None
    links: tuple[dict, ...]
    taken: float

    @property
    def name(self) -> str:
        return str(self.row["session"])

    def renamed(self, name: str) -> Seat:
        return replace(self, row={**self.row, "session": name})

    def stored(self) -> str:
        """As the row keeps it, for `seat_from`."""
        place = self.row.get("work_tree")
        tree = {name: place.get(name) for name in ("path", "main", "branch")} if isinstance(place, Mapping) else None
        where = {"profile": self.row.get("profile"), "cwd": self.row.get("cwd"), "work_tree": tree}
        return json.dumps({"session": self.name, "conversation": self.conversation, "path": self.path, **where})

    def size(self) -> int:
        """Of its conversation's file: unchanged, there is nothing new to read."""
        try:
            return os.stat(self.path).st_size if self.path else 0
        except OSError:
            return 0

    def row_now(self) -> Mapping[str, Any]:
        """Its row, standing in the main checkout once its worktree is gone: that one has the same commits."""
        place = self.row.get("work_tree")
        if not isinstance(place, Mapping) or os.path.isdir(str(place.get("path"))):
            return self.row
        return {**self.row, "work_tree": None, "cwd": place.get("main")}

    def sources(self, live: ReviewSources) -> ReviewSources:
        return replace(
            live,
            rows=lambda: [self.row_now()],
            conversation_of=lambda _session: self.conversation,
            transcripts=_SeatTracker(self, live.transcripts),
            rollout_of=lambda _profile, _conversation: self.path,
        )


class _SeatTracker(TranscriptTracker):
    """The tracker's word of one seat: the live one's while it still follows the same file under that name, else the copy."""

    def __init__(self, seat: Seat, live: TranscriptTracker) -> None:
        super().__init__()
        self._seat, self._live = seat, live

    def _followed(self) -> bool:
        return self._live.paths().get(self._seat.name) == self._seat.path

    def paths(self) -> dict[str, str]:
        return {self._seat.name: self._seat.path} if self._seat.path else {}

    def turn_opening(self, session: str) -> dict | None:
        return (self._live.turn_opening(session) if self._followed() else None) or self._seat.opening

    def pr_links(self, session: str) -> list[dict]:
        return self._live.pr_links(session) if self._followed() else [dict(link) for link in self._seat.links]


def seat_of(sources: ReviewSources, row: Mapping[str, Any], now: float) -> Seat | None:
    """A live session's seat, or None while its conversation cannot be found."""
    name, lineage = row["session"], clean_lineage(row.get("lineage"))
    conversation = sources.conversation_of(name)
    if lineage is None or not isinstance(conversation, str):
        return None
    kind = sources.kind_of(row.get("profile"))
    path = sources.rollout_of(row.get("profile"), conversation) if kind == "codex" else sources.transcripts.paths().get(name)
    opening = sources.transcripts.turn_opening(name) if kind != "codex" else None
    if kind in (None, "claude", "codex") and (path is None or (kind != "codex" and opening is None)):
        return None
    kept = {key: value for key, value in row.items() if key != "fresh"}
    return Seat(kept, lineage["id"], conversation, path, opening, tuple(sources.transcripts.pr_links(name)), now)


def seat_from(sources: ReviewSources, lineage: str, stored: str, now: float) -> Seat | None:
    """A seat that a row kept, or None when its conversation is no longer there. Its path is held to the same fence as a hook's."""
    said = json.loads(stored)  # the column takes nothing else
    name, conversation, profile = said.get("session"), said.get("conversation"), said.get("profile")
    if not isinstance(name, str) or not isinstance(conversation, str):
        return None
    row = {
        "session": name,
        "live": True,
        "lineage": {"id": lineage},
        **{key: said.get(key) for key in ("profile", "cwd", "work_tree")},
    }
    kind = sources.kind_of(profile)
    if kind == "codex":
        path = sources.rollout_of(profile, conversation)
        return Seat(row, lineage, conversation, path, None, (), now) if path is not None else None
    if kind not in (None, "claude"):
        return Seat(row, lineage, conversation, None, None, (), now)
    path, tracker = normalize_transcript_path(said.get("path")), TranscriptTracker()
    try:
        parts = os.stat(path).st_size // (MAX_READ_BYTES // 2) + 1 if path is not None else 0
    except OSError:
        return None
    for _ in range(parts):  # it reads one part at a time, to the last whole line of that
        tracker.update(name, path)
    opening = tracker.turn_opening(name)
    if opening is None or opening.get("sessionId") != conversation:
        return None
    return Seat(row, lineage, conversation, path, opening, tuple(tracker.pr_links(name)), now)


# ── The engine ────────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(eq=False)
class _Arm:
    """A conversation that is followed for the pull requests its calls open. With no call it only has a link that nobody looked
    at, and one reading says whose that is."""

    session: str
    #: When it was last armed.
    at: float
    #: When each call of it that opens one began, and how many were found.
    calls: list[float] = field(default_factory=list)
    found: int = 0
    seat: Seat | None = None
    #: Its seat is to be taken anew: the session may stand elsewhere by this call.
    moved: bool = True
    size: int = -1
    due: float = 0.0
    #: The links of it that GitHub was asked about: when one was opened never changes.
    judged: set[int] = field(default_factory=set)


@dataclass(frozen=True)
class _Found:
    """A pull request somebody named, before GitHub was asked. `opened_at` None: nobody said."""

    key: Key
    url: str
    owner: Callable[[], str | None]
    opened_at: float | None = None
    draft: bool | None = None
    seat: Seat | None = None
    #: The moments of the calls, one of which it must have been opened at. Empty: a call's own result names it.
    near: tuple[float, ...] = ()


class _Looked(NamedTuple):
    """What a look at one came to: `stored`, when it was opened, if this stored it, and `again`, whether to ask once more. Neither:
    it is no business of this pass."""

    stored: float | None = None
    again: bool = False


class Led(Protocol):
    """What the LEAD's reviews say of a worker (`lead/reviews.py`)."""

    def worker_of(self, group: str, branch: str) -> str | None: ...

    def covers(self, lineage: str) -> Cover | None: ...


@dataclass
class AutoReviews(SessionEngine):
    """A pass finds what is new, and starts one review at most (module note). `on` asks a switch by its key. `worked` is the
    worktree plugin's `worked_pulls`, with its `watch`. `lead`: None on a bridge without one. `restart_held`: whether a restart of
    the bridge is to have room (`update.py`)."""

    store: AutoReviewStore
    service: ReviewService
    sources: ReviewSources
    pulls: PullReviews
    on: Callable[[str], bool]
    worked: Callable[[bool], Iterable[Mapping[str, Any]]] = lambda _watch: ()
    lead: Callable[[], Led | None] = lambda: None
    restart_held: Callable[[], bool] = lambda: False
    log: Callable[[str], None] = lambda _line: None

    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _arms: list[_Arm] = field(default_factory=list, init=False, repr=False)
    _seats: dict[Key, Seat] = field(default_factory=dict, init=False, repr=False)
    #: Known and no business of this: opened before, or closed long ago.
    _passed: set[Key] = field(default_factory=set, init=False, repr=False)
    #: The newest number of each repository that is from before: every lower one is older still.
    _old: dict[str, int] = field(default_factory=dict, init=False, repr=False)
    #: Nobody's so far, and when that was last asked.
    _nobodys: dict[Key, float] = field(default_factory=dict, init=False, repr=False)
    _drafts: set[Key] = field(default_factory=set, init=False, repr=False)
    #: Whether the plugin's list had each for a draft at the last look. That list can be hours old, so only a change of it is news.
    _listed: dict[Key, bool] = field(default_factory=dict, init=False, repr=False)
    #: The links a conversation had when it was last read for whose they are, by its file.
    _met: set[tuple[str, Key]] = field(default_factory=set, init=False, repr=False)
    #: When a pull request is looked at again, how often it was put off, and since when.
    _later: dict[Key, tuple[float, int, float]] = field(default_factory=dict, init=False, repr=False)
    #: The snapshot's rows of this pass, built when somebody first needs them.
    _rows: list[Mapping[str, Any]] | None = field(default=None, init=False, repr=False)
    _watch_until: float = field(default=-math.inf, init=False, repr=False)
    _watch_next: float = field(default=-math.inf, init=False, repr=False)
    _links_due: bool = field(default=True, init=False, repr=False)
    #: The capability with STOPS as it was last read: when, and its reason. None: never, since they were switched on.
    _room: tuple[float, str | None] | None = field(default=None, init=False, repr=False)
    _ran: bool | None = field(default=None, init=False, repr=False)
    #: Each way the switch went that is not written yet, and when, oldest first: the file may be busy at the press.
    _owed: list[tuple[bool, float]] = field(default_factory=list, init=False, repr=False)
    _noting: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    NAME = "auto-reviews"

    def _log(self, line: str) -> None:
        self.log(line)

    def enabled(self) -> bool:
        """Is everything on that one needs?"""
        return self.on(REVIEW_AUTO_FEATURE) and not self._needs()

    def _needs(self) -> list[str]:
        return [key for key in REVIEW_AUTO_NEEDS if not self.on(key)]

    # ── From the bridge ──

    def switched(self) -> None:
        """A switch was saved, or the bridge starts: note when they went on or off, and look. The switch stands whatever becomes of
        the note: a file that is busy now is written at the next pass."""
        try:
            moved = self._note_switch()
        except sqlite3.Error as err:
            self._log(f"{self.NAME}: when they were switched is written later ({type(err).__name__})")
            moved = True
        ran, self._ran = self._ran, self.enabled()
        if moved or ran != self._ran:
            self._room = None
        if self._ran and ran is not True:  # what was opened while no bridge ran, or this one did not look
            self._stir()
        else:
            self.wake()

    def _note_switch(self) -> bool:
        """Write which way the switch went, and when it did. Whether that was news."""
        at = self.store.clock()
        with self._noting:
            on, moved = self.on(REVIEW_AUTO_FEATURE), False
            if self._last_noted() != on:  # never for a moment while nothing is owed: a send that asks then would be refused
                self._owed.append((on, at))
            while self._owed:
                moved |= self.store.switched(*self._owed[0])
                del self._owed[0]
        if moved:
            self._meet_links(arm=False)  # every one is from before
        return moved

    def _last_noted(self) -> bool | None:
        """Which way the switch went when it was last noted, written or not yet. None: the file does not say now."""
        if self._owed:
            return self._owed[-1][0]
        try:
            return self.store.since() is not None
        except sqlite3.Error:
            return None

    def recover(self) -> int:
        """Once, at the bridge's start, after `ReviewStore.recover`: what was never sent waits again. What was sent stays so."""
        return self.store.settle()

    def note_tool(self, session: str, payload: Mapping[str, Any]) -> None:
        """Every `PreToolUse`, a subagent's too: a regex over its command, and nothing unless it opens a pull request."""
        if opens_pr(payload) and self.enabled():
            self._arm(session, called=True)
            self._stir()

    def session_moved(self) -> None:
        """A turn ended, or a session did: what it opened may be on GitHub's list now."""
        if self.enabled():
            self._links_due = True
            self._stir()

    def heard(self, domain: str) -> None:
        """A change hint (`events.py`): a worker's pull request was opened, the button's was, or the list is new."""
        if domain in ("lead", "worktree") and self.enabled():
            self.wake()

    def review_ended(self) -> None:
        """A review is over, whoever asked for it, and it still counts as busy: a restart that it held has room from now on."""
        self.restart_held()
        self.wake()

    def rename(self, old: str, new: str, lineage: str | None) -> None:
        """The live session of this lineage has another name. A closed one that had `old` before it keeps that."""
        with self._lock:
            for arm in self._arms:
                if arm.session == old and (arm.seat is None or arm.seat.lineage == lineage):
                    arm.session, arm.seat = new, arm.seat.renamed(new) if arm.seat is not None else None
        if lineage is None:
            return
        for key, seat in list(self._seats.items()):
            if seat.lineage == lineage:
                self._seats[key] = seat.renamed(new)
        try:
            self.store.rename_seats(lineage, new)
        except sqlite3.Error as err:  # it costs the report its session's newer name, after a restart
            self._log(f"{self.NAME}: a seat keeps its old name ({type(err).__name__})")

    def forget(self, session: str) -> None:
        """The name is about to be another session's. An arm with a seat goes on: it is of the conversation, not the name."""
        with self._lock:
            self._arms = [arm for arm in self._arms if arm.session != session or arm.seat is not None]

    def known(self, row: Mapping[str, Any]) -> list[str]:
        """The pull requests the bridge knows for a session's, whatever its conversation says (`PullReviews.known`)."""
        lineage = _lineage(row)
        if lineage is None:
            return []
        worked = [str(one["url"]) for one in self._worked(watch=False) if self._owner(one, lambda: [row]) == lineage]
        return list(dict.fromkeys([*self.store.links(lineage), *worked]))

    def set_limit(self, limit: int) -> int:
        kept = self.store.set_limit(limit)
        self.wake()
        return kept

    def view(self) -> Json:
        """`GET /reviews/auto`. It reads what is stored and what was last read: no git, no GitHub, no sandbox."""
        on, needs = self.on(REVIEW_AUTO_FEATURE), self._needs()
        holds, stored = self.store.shown()
        room = self._room
        reason = self.service.last_reason() if room is None or not on or needs else room[1]
        if on and stored["waiting"] and self.restart_held():
            holds.add("restart")
        # What may have cost money stands first, then what the operator can do something about. The last two pass by themselves.
        held = next((name for name in ("failing", "day_full", "store_full", "restart", "busy") if name in holds), None)
        waits = "billed" if "billed" in holds else reason or held
        said = {"on": on, "needs": needs, "since": self.store.since() if on else None, "waits": waits if on else reason}
        return {**said, "limit_max": REVIEW_AUTO_LIMIT_MAX, **stored}

    def _arm(self, session: str, *, called: bool) -> None:
        now = self.monotonic()
        with self._lock:
            arm = next((arm for arm in self._arms if arm.session == session and self._same_conversation(arm)), None)
            if arm is None:
                arm = _Arm(session, now)
                self._arms.append(arm)
            elif arm.calls and not called:
                return
            if called:
                arm.calls.append(self.store.clock())
            arm.at, arm.due, arm.size, arm.moved, arm.judged = now, 0.0, -1, True, set()

    def _same_conversation(self, arm: _Arm) -> bool:
        return arm.seat is None or arm.seat.conversation == self.sources.conversation_of(arm.session)

    def _stir(self) -> None:
        self._watch_until = self.monotonic() + WATCH_SECONDS
        self.wake()

    # ── A pass ──

    def _look_after(self) -> float:
        return ARMED_TICK_SECONDS if self._arms else TICK_SECONDS

    def advance(self) -> None:
        self.tick()

    def tick(self) -> None:
        """One look. Module note, THE ORDER OF A PASS."""
        with self._pass:
            self._note_switch()
            if self.store.settle():  # also while they are off: nothing was sent, and the page would say that it was
                self._room = None  # what ended it may be the plan, or the login
            since = self.store.since()
            if since is None or not self.enabled():
                with self._lock:
                    self._arms = []
                self._open = False
                return
            self._rows = None
            busy = self._gather(since)
            busy |= self._start_one(since)
            if self._seats or self._drafts:  # a draft can wait for days, and an unsent attempt needs its seat once more
                old, waiting = self.monotonic() - SEAT_SECONDS, {pull.key for pull in self.store.waiting()}
                self._seats = {key: seat for key, seat in self._seats.items() if seat.taken > old or key in waiting}
                self._drafts &= waiting
            self._rows = None
            self._open = busy or bool(self._arms) or self.monotonic() < self._watch_until

    def _live(self) -> list[Mapping[str, Any]]:
        if self._rows is None:
            self._rows = [row for row in self.sources.rows() if row.get("live", True) and _lineage(row)]
        return self._rows

    def _row_of(self, lineage: str) -> Mapping[str, Any] | None:
        return next((row for row in self._live() if _lineage(row) == lineage), None)

    # ── What is new ──

    def _gather(self, since: float) -> bool:
        """Store every new pull request. Whether one is to be asked for again."""
        now = self.monotonic()
        if self._links_due or now < self._watch_until:  # a transcript is read a moment after its turn ends
            self._links_due = False
            self._meet_links(arm=True)
        self._follow_arms(since)
        again = False
        watch = now < self._watch_until and now >= self._watch_next
        if watch:
            self._watch_next = now + WATCH_EVERY_SECONDS
        listed: dict[Key, bool] = {}
        for one in self._worked(watch=watch):
            key = key_of(one.get("url"))
            if key is None:
                continue
            if (draft := one.get("draft")) is not None:
                listed[key] = bool(draft)
                if not draft and key in self._drafts and self._listed.get(key) is not False:
                    self._drafts.discard(key)
                    self._later.pop(key, None)
            owner = partial(self._owner, one, self._live)
            found = _Found(key, str(one["url"]), owner, one.get("opened_at"), draft)
            again |= self._consider(found, since).again
        self._listed = listed
        return again

    def _worked(self, *, watch: bool) -> list[Mapping[str, Any]]:
        try:
            return list(self.worked(watch))
        except Exception as err:  # noqa: BLE001 — a plugin bug is a pull request not seen, never a pass that ends
            self._log(f"{self.NAME}: the worktree plugin did not say its pull requests ({type(err).__name__})")
            return []

    def _owner(self, one: Mapping[str, Any], rows: Callable[[], list[Mapping[str, Any]]]) -> str | None:
        """The lineage a pull request of the plugin's is of (module note, WHOSE IT IS)."""
        if one.get("by") == "group":
            lead = self.lead()
            led = lead.worker_of(str(one.get("group")), str(one.get("branch"))) if lead is not None else None
            named = [row for row in rows() if row.get("session") == one.get("session")] if led is None else []
            return led if led is not None or not named else _lineage(named[0])
        with self._lock:
            arms = [arm.seat for arm in self._arms if arm.calls and arm.seat is not None and _stands(arm.seat.row, one)]
        if arms:
            return arms[-1].lineage
        standing = [row for row in rows() if _stands(row, one)]
        standing.sort(key=lambda row: age if isinstance(age := row.get("age_seconds"), int | float) else math.inf)
        return _lineage(standing[0]) if standing else None

    def _meet_links(self, *, arm: bool) -> None:
        """Note the links of every conversation, and `arm` each session with one that nobody looked at: a call that opened it may
        have been missed, as during a restart."""
        tracker = self.sources.transcripts
        for session, path in tracker.paths().items():
            keys = [key for link in tracker.pr_links(session) if (key := key_of(link.get("url"))) is not None]
            new = {(path, key) for key in keys if key not in self._passed} - self._met
            self._met |= new
            if arm and any(not self.store.has(key) for _path, key in new):
                self._arm(session, called=False)

    def _follow_arms(self, since: float) -> None:
        with self._lock:
            arms = [(arm, len(arm.calls)) for arm in self._arms]
        done: set[tuple[_Arm, int]] = set()
        for arm, calls in arms:
            now = self.monotonic()
            if now - arm.at > ARM_SECONDS:
                done.add((arm, calls))
                continue
            if now < arm.due:
                continue
            # Most results come within seconds. A call that takes long is asked about less often.
            arm.due = now + max(ARMED_TICK_SECONDS, (now - arm.at) / 4)
            if arm.moved:
                row = next((row for row in self._live() if row.get("session") == arm.session), None)
                seat = seat_of(self.sources, row, now) if row is not None else None
                if seat is not None and (arm.seat is None or arm.seat.conversation == seat.conversation):
                    arm.seat = seat
                arm.moved = arm.seat is None
                if arm.seat is None and (row is None or not calls):
                    done.add((arm, calls))
            if arm.seat is not None and (size := arm.seat.size()) != arm.size:
                arm.size = size
                if self._read_arm(arm, arm.seat, since):
                    done.add((arm, calls))
        with self._lock:  # one that got another call meanwhile goes on
            self._arms = [arm for arm in self._arms if (arm, len(arm.calls)) not in done]

    def _read_arm(self, arm: _Arm, seat: Seat, since: float) -> bool:
        """Read its conversation. Whether it is done with: each of its calls has its pull request, and no other is unread."""
        near = tuple(arm.calls)
        try:
            opened = self.pulls.at(seat.sources(self.sources)).opened(seat.lineage)
        except (EvidenceRefused, PullUnread):
            return not near
        named: dict[int, tuple[float, ...]] = dict.fromkeys(opened.made, ())
        if near:
            named |= dict.fromkeys(opened.linked - opened.made - arm.judged, near)
        stored, again = list[float](), opened.unsure
        for number, moments in sorted(named.items(), reverse=True):
            url = f"https://github.com/{opened.slug}/pull/{number}"
            key = key_of(url)
            if key is not None:
                said = self._consider(_Found(key, url, lambda: seat.lineage, seat=seat, near=moments), since)
                again |= said.again
                if said.stored is not None:
                    stored.append(said.stored)
                elif moments and not said.again:
                    arm.judged.add(number)
        for opened_at in sorted(stored):  # one from before the first call that still has none is of a call nobody heard of
            if arm.found < len(near) and opened_at >= near[arm.found] - LINK_BEFORE_SECONDS:
                arm.found += 1
        if again:
            arm.size = -1  # GitHub did not answer: read it again
        return not again and arm.found >= len(near)

    def _consider(self, found: _Found, since: float) -> _Looked:
        """Store it, if it is new and somebody's."""
        key = found.key
        if key in self._passed or self.store.has(key):
            return _Looked()
        now = self.store.clock()

        def old(opened_at: float | None, draft: bool | None) -> bool:
            return opened_at is not None and (opened_at <= since or (now - opened_at > MAX_AGE_SECONDS and draft is not True))

        if old(found.opened_at, found.draft) or (found.opened_at is None and key[1] <= self._old.get(key[0], 0)):
            self._passed.add(key)
            return _Looked()
        if self._put_off(key):
            return _Looked(again=True)
        if self.monotonic() - self._nobodys.get(key, -math.inf) < AGAIN_SECONDS:
            return _Looked()
        lineage = found.owner()
        if lineage is None:
            self._nobodys[key] = self.monotonic()
            return _Looked()  # something has to move first
        try:
            pull = self.pulls.look(_slug(found.url), key[1])
        except PullUnread:
            return _Looked(again=self._again(key))
        if pull.opened_at is None or old(pull.opened_at, pull.draft):
            self._passed.add(key)
            if pull.opened_at is not None and pull.opened_at <= since:
                self._old[key[0]] = max(key[1], self._old.get(key[0], 0))
            return _Looked()
        if pull.branch.startswith(SHIP_PREFIX):
            self._passed.add(key)
            return _Looked()
        if found.near and not _at_the_call(pull, found.near):
            return _Looked()  # it was only mentioned
        others = self.store.under_another_name(key, pull.opened_at)
        here = [self.pulls.same_repository(_slug(url), _slug(found.url)) for url in others]
        if True in here:
            self._passed.add(key)
            return _Looked()
        if None in here:
            return _Looked(again=self._again(key))
        self._later.pop(key, None)
        row = self._row_of(lineage) if found.seat is None else None
        seat = found.seat or (seat_of(self.sources, row, self.monotonic()) if row is not None else None)
        if seat is not None:
            self._seats[key] = seat
        kept = seat.stored() if seat is not None else None
        new = self.store.add(key, found.url, pull.title, lineage, pull.opened_at, draft=pull.draft, seat=kept)
        return _Looked(stored=pull.opened_at if new else None)

    # ── Putting one off ──

    def _put_off(self, key: Key) -> bool:
        kept = self._later.get(key)
        return kept is not None and self.monotonic() < kept[0]

    def _put(self, key: Key, seconds: float) -> None:
        self._later[key] = (self.monotonic() + seconds, 0, self.monotonic())

    def _again(self, key: Key) -> bool:
        """Something was not there: put it off, longer each time. False once that went on for EVIDENCE_SECONDS."""
        now = self.monotonic()
        _due, times, first = self._later.get(key) or (now, 0, now)
        first = first if times else now
        if now - first >= EVIDENCE_SECONDS:
            self._later.pop(key, None)
            return False
        self._later[key] = (now + min(AGAIN_SECONDS * 2**times, AGAIN_MAX_SECONDS), times + 1, first)
        return True

    # ── One start ──

    def _start_one(self, since: float) -> bool:
        """Start the oldest that can start. Whether there is something to look at again."""
        holds = self.store.holds()
        waiting = [pull for pull in self.store.waiting() if not self._let_go(pull, since, full="day_full" in holds)]
        if not waiting:
            # Nothing to send: what was refused is read again, so that a page does not ask for a login that is there.
            return not holds & {"failing", "billed"} and self._refused() is not None
        if holds or self.restart_held():
            return True
        for pull in waiting:
            if self._put_off(pull.key) or self._led(pull):
                continue
            if self._refused() is not None or self._begin(pull):
                return True
        return True

    def _let_go(self, pull: AutoPull, since: float, *, full: bool) -> bool:
        """Skip what is from before, too old, or over the limit of the day. A draft is none of these while it is one."""
        if pull.opened_at <= since:
            self.store.skip(pull, "too_old")
            return True
        over = self.store.clock() - pull.at > MAX_AGE_SECONDS
        if not (over or full):
            return False
        if pull.drafted and self._is_draft(pull, over=over):
            return False
        self.store.skip(pull, "too_old" if over else "day_full")
        return True

    def _is_draft(self, pull: AutoPull, *, over: bool) -> bool:
        if self._put_off(pull.key):
            return True
        try:
            said = self.pulls.look(_slug(pull.url), pull.number)
        except PullUnread:
            return self._again(pull.key) or not over
        if said.draft and said.state == "open":
            self._wait_for_draft(pull)
            return True
        return False

    def _wait_for_draft(self, pull: AutoPull) -> None:
        self.store.still_draft(pull)
        age = self.store.clock() - pull.opened_at
        self._drafts.add(pull.key)
        self._put(pull.key, min(max(DRAFT_SECONDS, age / 10), DRAFT_MAX_SECONDS))

    def _led(self, pull: AutoPull) -> bool:
        """Is its LEAD step's own review the one? Then it is skipped, or waits for that."""
        lead = self.lead()
        cover = lead.covers(pull.lineage) if lead is not None else None
        if cover is None:
            return False
        if cover.said == "reviewed":
            self.store.skip(pull, "reviewed")
            return True
        return cover.said == "working" or self.store.clock() - cover.since < LEAD_SECONDS

    def _refused(self) -> str | None:
        """Why nothing can be sent now. It proves the sandbox, so a yes and a no both stand for a while."""
        now = self.monotonic()
        if self._room is None or now - self._room[0] >= (LOOK_AGAIN_SECONDS if self._room[1] else ROOM_SECONDS):
            if self._room is not None and self._room[1] is None and not self.store.waiting():
                return None  # nothing to send, and nothing was wrong
            self._room = (now, self.service.unavailable(STOPS))
        return self._room[1]

    def _seat_for(self, pull: AutoPull) -> Seat | None:
        """Its seat: this bridge's own, the one its row kept, or one that is taken now."""
        seat = self._seats.get(pull.key)
        if seat is None and pull.seat is not None:
            seat = seat_from(self.sources, pull.lineage, pull.seat, self.monotonic())
        if seat is None and (row := self._row_of(pull.lineage)) is not None:
            seat = seat_of(self.sources, row, self.monotonic())
            if seat is not None:
                self.store.keep_seat(pull, seat.stored())
        if seat is not None:
            self._seats[pull.key] = seat
        return seat

    def _without_seat(self, pull: AutoPull) -> None:
        """It waits for one a while: its session may still come, or say where its conversation is."""
        if self._row_of(pull.lineage) is not None:
            self._missing.pop(pull.lineage, None)
            self._give_up_later(pull, "no_evidence")
        elif self._never_came(pull.lineage):
            self.store.skip(pull, "session_gone")

    def _give_up_later(self, pull: AutoPull, reason: str) -> None:
        if not self._again(pull.key):
            self.store.skip(pull, reason)

    def _begin(self, pull: AutoPull) -> bool:
        """Read its evidence and start its review. Whether this pass is over: one was started, or nothing can be now."""
        seat = self._seat_for(pull)  # a draft's too: its session may close before it is ready
        try:
            said = self.pulls.look(_slug(pull.url), pull.number)
            if said.state == "closed":
                self.store.skip(pull, "closed")
                return False
            if said.draft and said.state == "open":
                self._wait_for_draft(pull)
                return False
            if (had := self.store.reviewed(pull, said.head)) is not None:
                self.store.skip(pull, had)
                return False
            if seat is None:
                self._without_seat(pull)
                return False
            pulls = self.pulls.at(seat.sources(self.sources))
            pinned = pulls.pin(pull.lineage, _slug(pull.url), said)
        except PullUnread as unread:
            skips = {"too_large": "too_large", "unsupported_client": "unsupported", "other_repository": "no_evidence"}
            final = skips.get(unread.reason)
            if final is not None:
                self.store.skip(pull, final)
            else:
                self._give_up_later(pull, "no_evidence")
            return False
        except EvidenceRefused:
            self._give_up_later(pull, "no_evidence")
            return False
        if pinned.whole and prose_only(pinned.files):
            self.store.skip(pull, "docs_only")
            return False
        target = pinned.packet["target"]
        try:
            write = self.service.start_for_run(
                RunAudit(
                    pinned=pinned,
                    label=seat.name,
                    model=DEFAULT_REVIEW_MODEL,
                    list_usd=None,
                    moved=lambda: pulls.freshness(target)["state"] == "stale",
                    bind=lambda conn, audit, new: self.store.bind(conn, pull, audit, new),
                    allowed=lambda conn, audit: self.enabled() and not self._owed and self.store.may_send(conn, pull, audit),
                    stops=STOPS,
                )
            )
        except _Covered as covered:
            self.store.skip(pull, covered.reason)
            return False
        except _NotNow:  # a press came first, or the switch: the next pass says which
            return True
        except ReviewRefused:
            self._room = None  # read again why
            self._again(pull.key)
            return True
        self._later.pop(pull.key, None)
        self._log(f"{self.NAME}: pull request {pull.number} has its review, {write.review.id}")
        return True


def _lineage(row: Mapping[str, Any]) -> str | None:
    found = clean_lineage(row.get("lineage"))
    return found["id"] if found is not None else None


def _slug(url: str) -> str:
    """`owner/name` as its address has it."""
    named = repo_of(url)
    assert named is not None  # `key_of` read the same address
    return named[0]


def _at_the_call(pull: Pull, calls: Iterable[float]) -> bool:
    opened = pull.opened_at
    return opened is not None and any(-LINK_BEFORE_SECONDS <= opened - began <= LINK_AFTER_SECONDS for began in calls)


def _stands(row: Mapping[str, Any], one: Mapping[str, Any]) -> bool:
    """Does this session work in the worktree of that branch? By the tree's path, or by its name in the same repository where the
    plugin has no path for it."""
    place = row.get("work_tree")
    if not isinstance(place, Mapping) or not isinstance(place.get("path"), str):
        return False
    if isinstance(one.get("path"), str):
        return os.path.realpath(place["path"]) == os.path.realpath(one["path"])
    main, branch = place.get("main"), one.get("branch")
    return (
        bool(branch) and place.get("branch") == branch and os.path.realpath(str(main)) == os.path.realpath(str(one.get("main")))
    )
