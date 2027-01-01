"""One finished LEAD run as a packet: read from the rack's store and the run's folder, scrubbed, and under the limit.

READ ONLY. `collect_run` takes an open connection and only selects. It never takes a `RackDb`, because opening one
migrates the file. `open_snapshot` is how to get a connection to a store that is in use: SQLite's backup API copies it,
opened `mode=ro`, into a private temporary file. A long read then holds nothing of the live store, and a store from an
older version is migrated in the copy alone.

ONE TEXT, ONE ITEM. An answer that a tell carried is the `answer`, whole, and not also a `tell`. An event that only
says that a question, an answer or a tell exists is not evidence beside it (`_TOLD_ELSEWHERE`). The first line of an item
is the bridge's and says which one it is and what became of it. The rest is the text as it was written.

A FILE IS FOUND BY ITS DIGEST, never by a path a text names. A long tell and a saved report are read from the run's own
folder, and count only while their bytes are the recorded ones.

WHAT IS TAKEN OUT. `review_evidence.scrub` runs over every text before it is measured, cut or digested, and the operator's
home folder is written `~`: it names a person and teaches nothing.

THE CUTTING ORDER, one item at a time until the packet fits (`_cuts`):
  1. the plan's rules in the briefs, the latest brief first: they are the same in each, so one copy stays the longest;
  2. briefs of steps with no question, tell or failure, the longest first;
  3. reports, the longest first: shortened, then left out;
  4. the briefs that are left, the same way;
  5. events, then what was seen of checks and pull requests, the oldest first;
  6. decisions, tells, answers and questions, the longest first: shortened, then left out.
Each cut is an omission. The known lessons count toward the size and are never cut, because no omission could say so:
the caller bounds them, with `known_that_fit`. The same run gives the same packet every time.

A PROBLEM'S PACKET is made in `problem.py`, of the same `Item`s, cleaned, numbered and fitted here.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import sqlite3
import stat
import tempfile
from collections.abc import Callable, Iterable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

from tldrack.findings import compact_json, utf8_bytes
from tldrack.lead.brief import note_of
from tldrack.lead.runs import MAX_REPORT_BYTES, RUN_ID_RE, STEP_ID_RE
from tldrack.lead.tells import REFUSED, TELL_KIND, tell_id
from tldrack.lessons.wire import (
    LESSON_PACKET_MAX_BYTES,
    LESSON_REPOSITORY_RE,
    LESSON_TITLE_MAX,
    AnyPacket,
    Evidence,
    Known,
    Omission,
    Packet,
    Step,
    check_packet,
)
from tldrack.plan_doc import without_rules
from tldrack.rack_db import BUSY_TIMEOUT, migrate
from tldrack.review_evidence import CUT_MARK, _cut, one_line, scrub
from tldrack.review_wire import digest_of

#: What the known lessons may take of a packet: nothing here cuts them.
KNOWN_MAX_BYTES = 64 * 1024

#: Why a run has no packet.
NO_PACKET_REASONS = ("no_run", "not_ended", "no_repository", "no_steps", "too_large")

#: Bytes that stay of a report, a brief and a message when each is shortened, before any is left out.
REPORT_KEPT_BYTES = 16 * 1024
BRIEF_KEPT_BYTES = 2 * 1024
MESSAGE_KEPT_BYTES = 1024
#: More than an item takes in the packet beside its text.
_ROW_BYTES = 256
#: `Tells.accept` stores this much of an answer on its question (lead/tells.py).
RESOLUTION_MAX = 1000

#: Events whose whole content is another item: the question, the tell or the decision they name.
_TOLD_ELSEWHERE = frozenset({"asked", "told", "tell_done", "answered", "dismissed", "held", "withdrawn"})
#: Events about how the run was kept going, not about what a step did.
_HOUSEKEEPING = frozenset(
    {"cap", "base", "merge_mode", "scope", "scope_asked", "scope_kept", "scope_unclear", "resumed", "route_wait"}
)
_KIND_OF_EVENT = {"ci": "ci", "pr": "pr", "merged": "pr"}
_FAILURES = frozenset({"failed", "blocked", "stopped", "gone", "never_started", "abandoned"})

_MARKER = re.compile(r'<lead-message [^>]*\brun="(?P<run>[^"]*)"[^>]*/> ')


class NoPacket(Exception):
    """This run, or this problem, has no packet. `reason` is one of `NO_PACKET_REASONS`. The message quotes nothing of it."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"no packet of it: {reason}")
        self.reason = reason


@contextmanager
def open_snapshot(path: Path) -> Iterator[sqlite3.Connection]:
    """A connection to a private copy of the store at `path`, at the current schema. The copy goes with the block."""
    with tempfile.TemporaryDirectory(prefix="tldrack-snapshot-") as folder:  # 0700
        copy = Path(folder) / "snapshot.sqlite"
        os.close(os.open(copy, os.O_CREAT | os.O_RDWR, 0o600))
        with closing(sqlite3.connect(copy, isolation_level=None)) as conn:
            uri = f"{path.resolve().as_uri()}?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=BUSY_TIMEOUT)) as source:
                source.backup(conn)
            conn.row_factory = sqlite3.Row
            migrate(conn)
            conn.execute("PRAGMA query_only = ON")
            yield conn


def known_that_fit(first_to_last: Iterable[Known]) -> list[Known]:
    """As many of a repository's lessons as may go in one packet, and the other way round: what came first is read last. Which
    come first, and so are never the ones left out: owned by `store.py` `LessonStore.known`, see the note there."""
    kept: list[Known] = []
    room = KNOWN_MAX_BYTES
    for known in first_to_last:
        room -= utf8_bytes(compact_json(known)) + 1
        if room < 0:
            break
        kept.append(known)
    return kept[::-1]


def collect_run(conn: sqlite3.Connection, run_root: Path, run_id: str, known: Iterable[Known]) -> Packet:
    """The packet of one ended run, or `NoPacket`. `run_root` holds a folder for each run; `known` are the lessons its
    repository already has."""
    run = _run_of(conn, run_id)
    reader = _Reader(conn, run_root / run_id, run)
    reader.read()
    return _fitted(run, reader, list(known))


def _run_of(conn: sqlite3.Connection, run_id: str) -> sqlite3.Row:
    run = next(iter(select(conn, "SELECT * FROM lead_runs WHERE id = ?", run_id)), None)
    if run is None or not RUN_ID_RE.fullmatch(run_id):
        raise NoPacket("no_run")
    if run["state"] != "ended":
        raise NoPacket("not_ended")
    if not LESSON_REPOSITORY_RE.fullmatch(run["repo"] or ""):
        raise NoPacket("no_repository")
    return run


def select(conn: sqlite3.Connection, sql: str, *args: object) -> list[sqlite3.Row]:
    """What a read-only query answers, by column name."""
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row  # whatever the caller's connection answers with
    return cursor.execute(sql, args).fetchall()


# ── Text ──────────────────────────────────────────────────────────────────────────────────────────────────────────


def clean(text: str) -> tuple[str, bool]:
    """`text` as the packet may hold it, and whether a secret was taken out."""
    plain = text.encode("utf-8", "replace").decode("utf-8")  # an event's JSON can hold half a character
    home = str(Path.home())
    if home != "/":
        plain = re.sub(rf"{re.escape(home)}(?![\w.-])", "~", plain)
    scrubbed = scrub(plain)
    return scrubbed, scrubbed != plain


def spaced(text: str) -> str:
    """`text` with a space for each character that is not printed: how the map draws a line in a brief (`project_map/near.py`), and so one
    of the ways that `own_words.py` reads one."""
    return "".join(char if char.isprintable() else " " for char in text)


def title_line(title: str, otherwise: str, limit: int = LESSON_TITLE_MAX) -> str:
    """A run's or a step's title as the wire takes one, or `otherwise`, its id, when nothing is left of it."""
    flat = re.sub(r"[\x80-\x9f]", " ", clean(title)[0])  # `one_line` keeps these, and the wire refuses them
    return one_line(flat, limit) or otherwise


def kept_bytes(path: Path) -> tuple[bytes | None, str | None]:
    """What the bridge kept at `path`, or None and why: `missing` or `unreadable`. A longer file than any that is kept is cut."""
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                return None, "unreadable"
            return file.read(MAX_REPORT_BYTES + 1), None
    except OSError as error:
        return None, "missing" if error.errno in (errno.ENOENT, errno.ENOTDIR) else "unreadable"


def _kept_text(path: Path, sha256: str) -> tuple[str | None, str | None]:
    """The text the bridge kept at `path`, or None and the omission's reason. Other bytes than the recorded ones mean
    that the recorded text is gone."""
    data, lost = kept_bytes(path)
    if data is None:
        return None, lost
    if hashlib.sha256(data).hexdigest() != sha256:
        return None, "missing"
    try:
        return data.decode("utf-8"), None
    except UnicodeDecodeError:
        return None, "unreadable"


# ── Tells ─────────────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Tell:
    """One message from the lead to a step's worker. `at` is when it reached the worker, else when it was sent.
    `undelivered` says why it never did. `text` is None when it is gone, and `lost` is then the omission's reason.
    `question` is the one it was sent to answer, and `settled` whether it still does."""

    id: str
    step: str
    at: float
    text: str | None
    lost: str | None
    undelivered: str | None
    source: str | None
    question: str | None
    settled: bool


def tells_of(conn: sqlite3.Connection, run_root: Path, run_id: str) -> list[Tell]:
    """Every tell of a run in the order it was sent, those from before `lead_tells` existed included."""
    receipts = select(
        conn,
        "SELECT t.*, q.text, q.delivered_at, q.dropped FROM lead_tells t LEFT JOIN typed_queue q ON q.id = t.id "
        "WHERE t.run_id = ? ORDER BY t.id",
        run_id,
    )
    tells = [_tell(row, row["step_id"], row["at"], run_root / run_id, receipt=row) for row in receipts]
    tells += [_tell(row, step, row["queued_at"], run_root / run_id) for row, step in _tells_without_receipt(conn, run_id)]
    return sorted(tells, key=lambda tell: int(tell.id.removeprefix("T-")))


def _tell(line: sqlite3.Row, step: str, sent_at: float, folder: Path, receipt: sqlite3.Row | None = None) -> Tell:
    text, lost = line["text"], "missing" if line["text"] is None else None
    if text is not None and (note := note_of(text)):
        text, lost = _kept_text(folder / "tells" / f"{note['sha256'][:16]}.md", note["sha256"])
    elif text is not None:
        text = _MARKER.sub("", text, count=1) if _MARKER.match(text) else text
    delivered_at = line["delivered_at"]
    undelivered = None
    if delivered_at is None:
        refused = receipt["reason"] if receipt is not None and receipt["outcome"] == REFUSED else None
        undelivered = line["dropped"] or refused or "it was still waiting"
    return Tell(
        id=tell_id(line["id"]),
        step=step,
        at=sent_at if delivered_at is None else delivered_at,
        text=text,
        lost=lost,
        undelivered=undelivered,
        source=receipt["source"] if receipt is not None else None,
        question=receipt["question"] if receipt is not None else None,
        settled=receipt is not None and bool(receipt["question_settled"]),
    )


def _tells_without_receipt(conn: sqlite3.Connection, run_id: str) -> list[tuple[sqlite3.Row, str]]:
    """The queue's `tell` lines with no receipt, each with its step. A line names only a session, and a session's name is
    used again, so it belongs to the last step that spawned that session before the line was queued."""
    run = select(conn, "SELECT created_at, ended_at FROM lead_runs WHERE id = ?", run_id)[0]
    spawns: dict[str, list[tuple[float, str, str]]] = {}
    for row in select(conn, "SELECT run_id, step_id, at, detail FROM lead_events WHERE kind = 'spawned' ORDER BY at, id"):
        session = _detail(row).get("session")
        if isinstance(session, str) and row["step_id"]:
            spawns.setdefault(session, []).append((row["at"], row["run_id"], row["step_id"]))
    for row in select(conn, "SELECT step_id, worker_session FROM lead_steps WHERE run_id = ? ORDER BY ord", run_id):
        if row["worker_session"] and row["worker_session"] not in spawns:
            spawns[row["worker_session"]] = [(run["created_at"], run_id, row["step_id"])]
    found = []
    for line in select(
        conn,
        "SELECT q.* FROM typed_queue q LEFT JOIN lead_tells t ON t.id = q.id WHERE q.kind = ? AND t.id IS NULL ORDER BY q.id",
        TELL_KIND,
    ):
        earlier = [spawn for spawn in spawns.get(line["session"], ()) if spawn[0] <= line["queued_at"]]
        if not earlier or earlier[-1][1] != run_id or (run["ended_at"] is not None and line["queued_at"] > run["ended_at"]):
            continue
        marker = _MARKER.match(line["text"])
        if marker is None or marker["run"] == run_id:
            found.append((line, earlier[-1][2]))
    return found


def _detail(event: sqlite3.Row) -> dict[str, Any]:
    try:
        detail = json.loads(event["detail"])
    except ValueError:
        return {}
    return detail if isinstance(detail, dict) else {}


# ── The run, item by item ─────────────────────────────────────────────────────────────────────────────────────────


@dataclass
class Item:
    """One text on its way into the packet. `cut`: the omission's reason once some or all of it went."""

    kind: str
    step: str | None
    at: float
    text: str
    secret: bool
    cut: str | None = None

    @classmethod
    def of(cls, kind: str, step: str | None, at: float, text: str) -> Item:
        return cls(kind, step, at, *clean(text))

    def leave_out(self) -> int:
        """The most bytes of packet this saves, as `shorten` answers too."""
        saved = _ROW_BYTES + utf8_bytes(compact_json(self.text))
        self.text, self.cut = "", "too_large"
        return saved

    def shorten(self, text: str) -> int:
        saved = utf8_bytes(compact_json(self.text)) - utf8_bytes(compact_json(text))
        self.text, self.cut = text, "truncated"
        return saved

    def reasons(self) -> Iterator[str]:
        if self.cut:
            yield self.cut
        if self.secret and self.text:
            yield "secret"


@dataclass
class _Reader:
    """Reads one run. `items` in the order they were read, `lost` for what the record names and nobody has, `troubled`
    for the steps whose brief is cut late."""

    conn: sqlite3.Connection
    folder: Path
    run: sqlite3.Row
    steps: list[Step] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)
    lost: list[Omission] = field(default_factory=list)
    troubled: set[str] = field(default_factory=set)

    def read(self) -> None:
        run_id = self.run["id"]
        rows = select(self.conn, "SELECT * FROM lead_steps WHERE run_id = ? ORDER BY ord", run_id)
        events = select(self.conn, "SELECT * FROM lead_events WHERE run_id = ? ORDER BY id", run_id)
        if not rows:
            raise NoPacket("no_steps")
        self.steps = [
            Step(id=row["step_id"], title=title_line(row["title"], row["step_id"]), kind=row["kind"], state=row["state"])
            for row in rows
        ]
        self._briefs(rows, events)
        self._questions(tells_of(self.conn, self.folder.parent, run_id), events)
        self._decisions()
        self._events(events)
        self._reports(rows, events)
        self.items.sort(key=lambda item: item.at)

    def _add(self, kind: str, step: str | None, at: float | None, text: str) -> None:
        when = self.run["created_at"] if at is None else at
        self.items.append(Item.of(kind, self._known_step(step), when, text))

    def _lose(self, kind: str, step: str | None, reason: str) -> None:
        self.lost.append(Omission(kind=kind, step=self._known_step(step), reason=reason))

    def _known_step(self, step: str | None) -> str | None:
        return step if any(known["id"] == step for known in self.steps) else None  # a refused tell may name any step

    def _briefs(self, rows: list[sqlite3.Row], events: list[sqlite3.Row]) -> None:
        for row in rows:
            spawned = next((e["at"] for e in events if e["kind"] == "spawned" and e["step_id"] == row["step_id"]), None)
            self._add("brief", row["step_id"], spawned, row["brief"])
            if row["state"] in ("failed", "abandoned"):
                self.troubled.add(row["step_id"])

    def _questions(self, tells: list[Tell], events: list[sqlite3.Row]) -> None:
        answers = {tell.question: tell for tell in tells if tell.question and tell.settled}
        told_at = {_detail(event).get("question"): event["at"] for event in events if event["kind"] == "told"}
        for row in select(self.conn, "SELECT * FROM worker_questions WHERE run_id = ? ORDER BY opened_at, id", self.run["id"]):
            qid, step, answer = row["id"], row["step_id"], answers.pop(row["id"], None)
            self.troubled.add(step)
            waits = "blocking" if row["blocking"] else f"meanwhile: {row['assumption']}"
            became = f", passed to the operator as {row['decision_key']}" if row["decision_key"] else ""
            if row["state"] == "open":
                became = ", never answered"
            self._add("question", step, row["opened_at"], f"{qid}, {waits}{became}\n{row['text']}")
            if answer is not None and answer.text is not None:
                self._add("answer", step, answer.at, f"{qid}, answered in {_heading(answer)}\n{answer.text}")
            elif row["state"] == "resolved" and row["resolution"]:
                at = answer.at if answer is not None else told_at.get(qid)
                by = f" by {row['source']}" if row["source"] else ""
                self._add("answer", step, at or row["opened_at"], f"{qid}, answered{by}\n{row['resolution']}")
                if answer is not None and len(row["resolution"]) >= RESOLUTION_MAX:
                    self._lose("answer", step, "truncated")  # the whole of it was in the file that is gone
            elif row["state"] == "resolved":
                self._lose("answer", step, answer.lost if answer is not None and answer.lost else "missing")
        for tell in tells:
            if tell.question in answers or not tell.settled:
                self._tell(tell)

    def _tell(self, tell: Tell) -> None:
        self.troubled.add(tell.step)
        if tell.text is None:
            self._lose("tell", tell.step, tell.lost or "missing")
            return
        about = f", about {tell.question}" if tell.question else ""
        self._add("tell", tell.step, tell.at, f"{_heading(tell)}{about}\n{tell.text}")

    def _decisions(self) -> None:
        run_id = self.run["id"]
        links = select(self.conn, "SELECT * FROM decision_steps WHERE run_id = ? ORDER BY decision_key, step_id", run_id)
        for row in select(self.conn, "SELECT * FROM decisions WHERE run_id = ? ORDER BY opened_at, key", run_id):
            steps = [link["step_id"] for link in links if link["decision_key"] == row["key"]]
            self.troubled.update(steps)
            lines = [f"{row['key']}, {'blocking' if row['blocking'] else 'not blocking'}, {row['state']}"]
            lines += [f"Steps: {', '.join(steps)}"] if steps else []
            lines += [row["title"]] if row["title"] == row["detail"] else [row["title"], row["detail"]]
            if row["options"]:
                lines.append(f"Options: {' | '.join(map(str, json.loads(row['options'])))}")
            if row["assumption"]:
                lines.append(f"Assumed meanwhile: {row['assumption']}")
            if row["answer"]:
                lines.append(f"{'Answer' if row['state'] == 'answered' else 'Reason'}: {row['answer']}")
            if row["contradicts"]:
                lines.append("The answer contradicts what was assumed.")
            at = row["opened_at"] if row["answered_at"] is None else row["answered_at"]
            self._add("decision", steps[0] if len(steps) == 1 else None, at, "\n".join(line for line in lines if line))

    def _events(self, events: list[sqlite3.Row]) -> None:
        for event in events:
            kind, step, detail = event["kind"], event["step_id"], _detail(event)
            if step and (kind in _FAILURES or (kind == "ci" and detail.get("ci") == "failing")):
                self.troubled.add(step)
            if kind == "answered":  # the decision says the rest, but not which steps went back to work
                for reopened in detail.get("reopened") or ():
                    self._add("event", str(reopened), event["at"], f"reopened by {detail.get('decision')}")
            if kind not in _TOLD_ELSEWHERE | _HOUSEKEEPING:
                said = f" {json.dumps(detail, ensure_ascii=False)}" if detail else ""
                self._add(_KIND_OF_EVENT.get(kind, "event"), step, event["at"], f"{kind}{said}")

    def _reports(self, rows: list[sqlite3.Row], events: list[sqlite3.Row]) -> None:
        for row in rows:
            step = row["step_id"]
            if not row["report_sha256"] or not STEP_ID_RE.fullmatch(step):
                continue
            text, lost = _kept_text(self.folder / "reports" / f"{step}.md", row["report_sha256"])
            if text is None:
                self._lose("report", step, lost or "missing")
                continue
            saved = [event["at"] for event in events if event["kind"] == "ready" and event["step_id"] == step]
            self._add("report", step, saved[-1] if saved else row["closed_at"], text)
        if self.run["report"]:
            self._add("report", None, self.run["ended_at"], f"The lead's closing report\n{self.run['report']}")


def _heading(tell: Tell) -> str:
    cited = f", citing {tell.source}" if tell.source else ""
    return f"{tell.id}{cited}" + (f", never delivered: {tell.undelivered}" if tell.undelivered else "")


# ── The size ──────────────────────────────────────────────────────────────────────────────────────────────────────


def evidence_of(items: Iterable[Item]) -> list[Evidence]:
    """What is left of these items, numbered in their order."""
    left = [item for item in items if item.text]
    return [
        Evidence(id=f"e{n}", kind=item.kind, step=item.step, at=int(item.at), text=item.text, digest=digest_of(item.text))
        for n, item in enumerate(left, 1)
    ]


def omissions_of(items: Iterable[Item]) -> list[Omission]:
    return [Omission(kind=item.kind, step=item.step, reason=reason) for item in items for reason in item.reasons()]


def _packet(run: sqlite3.Row, reader: _Reader, known: list[Known]) -> Packet:
    return Packet(
        run=run["id"],
        steps=reader.steps,
        repository=run["repo"],
        evidence=evidence_of(reader.items),
        omissions=[*reader.lost, *omissions_of(reader.items)],
        known=known,
    )


_Made = TypeVar("_Made", bound=AnyPacket)


def fitted(build: Callable[[], _Made], cuts: Iterator[int]) -> _Made:
    """What `build` makes once it fits a packet. Each step of `cuts` changes one item that `build` reads, and says the most bytes
    that saved."""
    packet = build()
    while (over := utf8_bytes(compact_json(packet)) - LESSON_PACKET_MAX_BYTES) > 0:
        saved = 0
        for most in cuts:  # it is measured again only once it may fit, and so never cut further than it must be
            saved += most
            if saved >= over:
                break
        else:
            if not saved:
                break
        packet = build()
    if not packet["evidence"]:
        raise NoPacket("too_large")
    return packet


def _fitted(run: sqlite3.Row, reader: _Reader, known: list[Known]) -> Packet:
    return check_packet(fitted(lambda: _packet(run, reader, known), _cuts(reader.items, reader.troubled)))


def _cuts(items: list[Item], troubled: set[str]) -> Iterator[int]:
    """Makes one cut each time it is asked, in the module note's order, and says the most bytes it saved."""

    def of(*kinds: str) -> list[Item]:
        return [item for item in items if item.kind in kinds]

    briefs = of("brief")
    for brief in reversed(briefs):
        shorter = without_rules(brief.text, CUT_MARK)
        if shorter != brief.text:
            yield brief.shorten(shorter)
    yield from leave_out(_longest(brief for brief in briefs if brief.step not in troubled))
    yield from shorten(of("report"), REPORT_KEPT_BYTES)
    yield from shorten(briefs, BRIEF_KEPT_BYTES)
    yield from leave_out(of("event") + of("ci", "pr"))
    yield from shorten(of("decision", "tell", "answer", "question"), MESSAGE_KEPT_BYTES)


def _longest(items: Iterable[Item]) -> list[Item]:
    return sorted((item for item in items if item.text), key=lambda item: -utf8_bytes(item.text))


def leave_out(items: Iterable[Item]) -> Iterator[int]:
    for item in items:
        yield item.leave_out()


def shorten(items: list[Item], most: int, *, then_leave_out: bool = True) -> Iterator[int]:
    for item in _longest(items):
        shorter, went = _cut(item.text, most, tail_only=False)
        if went:
            yield item.shorten(shorter)
    if then_leave_out:
        yield from leave_out(_longest(items))
