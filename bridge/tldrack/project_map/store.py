"""What is kept of each project in rack.sqlite: which repository it is, every event of it, and an index that can be made again.

FOUR KINDS OF ROWS, KEPT APART (rack_db.py V40):

- `map_projects` and `map_bindings` are the operator's private settings: the label, the switch, and which repository a project
  is and was. They have a revision of their own.
- `map_events` is what was said: one row for each version of a source, a record, an edge or a run cursor. Nothing removes one, and nothing
  but an erase edits one (§ AN ERASE). What the operator said is an event like any other, that only the operator can follow with another.
- `map_quotes` is the part of an event that only quotes its source (QUOTED, DRAFTED). `purge_quotes` removes it, and the event stands
  with that field null. No rule of the wire rests on a quoted field, so nothing else changes. When a saved
  report is deleted, what quotes it goes too (§ A DELETED REPORT).
- `map_index`, `map_index_cites` and `map_index_state` are made of the events. `rebuild_index` makes them again.

A DELETED REPORT takes what was made of its words along, in two stages. Nothing watches for it: whatever answers with words of the
project looks first (`_looked_at`), and says as an event of the source that it is gone, or that it is back.

1. HIDDEN AT ONCE. While the report is gone, no version of a record that rests on it has its quotes, in no view, at no earlier cutoff
   and for nobody. They are there again once the report is. What is written over such a record meanwhile keeps what it cannot see.
2. REMOVED FOR GOOD by the first look that still finds it gone KEPT_HIDDEN seconds after the event that said so. A report that came back
   in between starts again.

Only a report that is proved deleted counts. One that cannot be read, or whose folder of runs is away, hides nothing, shows nothing that
was hidden and removes nothing. What the operator wrote, each title and each reason stay.

AN ERASE IS THE ONE EDIT. `erase_text` puts a marker in place of some words in every row of a project that has them, and it is the only
function that changes a row of `map_events`, `map_quotes`, `map_feature_versions` or `map_link_events`. The file holds that too: without the
mark that only this function sets, inside its own transaction, each of these tables refuses an edit (rack_db.py V54), and with it a row
still keeps its revision, its time, who said it and its press. No row is added or removed, so a view of a revision has the same things in
the same order as before. What is known of an erased text afterwards, and how: `erased.py`.

WHAT IS SAID LATER is compared with that first. What the bridge reads from a source gets the marker, and `said` stays the digest of what the
source said, so a source that did not change is still nothing new. Nobody else's words are changed: what the operator or a session
writes with an erased text in it is refused (`refuse_erased`), so an old tab and a card that is sent again bring nothing back.

THE FILE still has the old bytes after that, in pages that nothing uses, in the free part of others and in the write-ahead log.
`clean_erased` makes the file again without them. That it is owed is in the same transaction as the erase, so a bridge that stops in between
does it at its next start.

A REVISION is of the project. An event takes the next one, and nothing removes an event, so the newest event's is the
project's. `observed_at` never goes back, whatever the clock does: a time and a revision then cut the history at one place, and
`read_as_of` turns either into a revision. A view of a revision is the same for good, but for quotes that were purged and words that were
erased.

WHAT HOLDS AT ONE REVISION HOLDS IN EVERY VIEW. An append checks an item alone (`wire.py`) and then beside what is there:
what it names is in this project, nothing goes round that may not, and what closes a branch can close one. So no page of a view
is refused for what an earlier write left.

ONE PROJECT CANNOT SEE ANOTHER. Every statement names the project, every id in an item has to be held by it already, and an id of
another project is refused as one that never was (`unknown_ref`). Before each read and write the project's repository is
looked at again (`scope.py`): one that moved, or that two rows fit, refuses until the operator reconciles it. The one read
across projects is `project_of_record`, which never guesses.

THREE WAYS TO SAY THE SAME THING TWICE, none of which stores anything:

- a press that was here before (`press`, with `asked`, the request) is answered with what it made. The same press with another
  request is `press_conflict`;
- a write at a revision that is over (`if_rev`) is `stale_rev`, with the item as it is;
- the bridge may leave both out, because it says what a source says now. If that is what was said last, nothing is new.

WHO MAY SAY IT ANEW. The operator anything, the bridge all but what the operator said, a session only what it said itself. Only
the bridge says what a source is and what proves a result: anyone else's result is a claim. It says no idea: what it reads can answer
one, and closes none.

SOME EVENTS ARE OF THE OPERATOR ALONE (`OWN_KINDS`): what the operator means, beside what the project shows. They take their place among
the revisions, so that it can be said what was meant when something happened. The index leaves them out, and with it every page, search
and link, and so does `observations`. Only `MapView.own` has them, and whoever asks for that lets nobody but the operator see it.

FULL IS A REFUSAL, NEVER AN EVICTION. The last MAP_OPERATOR_BYTES of a project, and its last MAP_OPERATOR_EVENTS, are only
the operator's, so no agent can take the room for a decision. A disk with no room is the same refusal. Either way the whole
batch is rolled back.

WHO MAY ASK is not here. A route proves the operator or the session and says it in `producer`.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import asdict, dataclass, field, replace
from types import MappingProxyType
from typing import Any, Protocol, TypeVar, cast

from tldrack.findings import FINDING_SUBMISSION_ID_RE, compact_json, utf8_bytes
from tldrack.project_map.erased import Begins, Change, Cover, Erasure, changes_in, sought
from tldrack.project_map.scope import Repository, ScopeRefused, Served, check_repository, repository_at
from tldrack.project_map.wire import (
    MAP_ACYCLIC_RELATIONS,
    MAP_NODE_KINDS,
    MAP_PAGE_DEFAULT,
    MAP_PAGE_MAX,
    MAP_PROJECTS_MAX,
    MAP_REFUSALS,
    MAP_REPLY_MAX,
    MAP_SEARCH_LOOK_MAX,
    Edge,
    MapInvalid,
    ProjectRef,
    Record,
    SourceRef,
    can_settle,
    check_edge,
    check_project,
    check_record,
    check_source,
    edge_id,
    node_kind,
)
from tldrack.rack_db import RackDb

#: Events of one project, and the bytes of all of them with their quotes.
MAP_EVENTS_MAX = 50_000
MAP_PROJECT_MAX_BYTES = 64 * 1024 * 1024
MAP_STORE_MAX_BYTES = 256 * 1024 * 1024
#: The part of each that only the operator's own events may fill.
MAP_OPERATOR_EVENTS = 5_000
MAP_OPERATOR_BYTES = 8 * 1024 * 1024
#: Events that one session may add to one project.
MAP_SESSION_EVENTS_MAX = 500
#: Events in one transaction.
MAP_BATCH_MAX = 500

#: Erases of one project. Each is compared with all that is said later.
MAP_ERASURES_MAX = 500

#: What an index is made like. A bridge that makes it otherwise takes the next number, and each project's is made again when it
#: is next asked for.
INDEX_VERSION = 1

#: The fields that only quote the source, by kind. Each may be null whatever the rest says. A card quotes the turn that wrote
#: it, and so does the scope of a result that has one. `reason` is none of them: a branch is closed by it.
QUOTED: Mapping[str, tuple[str, ...]] = MappingProxyType({"result": ("outcome", "limits", "card"), "decision": ("detail",)})
#: The same of an idea that a session drafted, for it may quote what it read. The operator who accepts a draft does not write it, so
#: each of these stays a quote for as long as it is handed on unchanged. What the operator writes is never one, and neither is the
#: scope of a settled idea: the operator says it with `settle`, and the wire rests on it. A title cannot be null, so it is none.
DRAFTED = ("detail", "test", "owner", "revisit", "scope")

#: The kinds of event that only the operator writes and reads (module note), and what has each: `goals.py`, `coverage.py`, `revisit.py`,
#: `proposals.py`.
OWN_KINDS = ("goals", "cases", "revisits", "proposals")
#: The field of such an event that is made of what others said, by kind. It is kept as a quote, and the event's `cites` has every id that it
#: was made of, so `purge_quotes` takes it with any of them.
_OWN_QUOTED: Mapping[str, str] = MappingProxyType({"proposals": "says"})
#: Events that are nothing to open or to cite. `history` is a run's cursor.
_NOT_INDEXED = ("history", *OWN_KINDS)
_RECORD_KINDS = MAP_NODE_KINDS[1:]
_OPERATOR = "operator"
_BRIDGE = "bridge"

Item = SourceRef | Record | Edge
#: What is said of a thing: all its fields but those the store stamps, or a function that makes them of the thing as it is.
Said = Mapping[str, Any] | Callable[[Item], Mapping[str, Any]]


_Each = TypeVar("_Each")


def in_batches(items: Sequence[_Each], most: int = MAP_BATCH_MAX) -> Iterator[Sequence[_Each]]:
    """`items` in the same order, at most `most` at a time."""
    for start in range(0, len(items), most):
        yield items[start : start + most]


class MapRefused(Exception):
    """A refusal of the wire (MAP_REFUSALS), which stored nothing. `current` comes with `stale_rev`: the item, the project, or
    what else a part of the map changes, as it is. The message never quotes what was sent."""

    def __init__(self, code: str, message: str, current: Item | MapProject | Mapping[str, Any] | None = None) -> None:
        if code not in MAP_REFUSALS:
            raise ValueError(f"unknown refusal {code!r}")
        super().__init__(message)
        self.code = code
        self.current = current


@dataclass(frozen=True)
class MapProject:
    """An enrolled project. `rev` is that of its settings. `repository` is None once another repository took its place."""

    id: str
    label: str
    enabled: bool
    rev: int
    repository: Repository | None
    enrolled_at: int
    updated_at: int

    def wire(self) -> ProjectRef:
        """All that a reply says of it: where it is stays on the bridge."""
        return {"id": self.id, "label": self.label}


@dataclass(frozen=True)
class MapEvent:
    """One thing to be said (module note). `producer` is a wire actor: who says it, as the caller proved. `subject` names what is
    said anew; left out, it is the id in `said`, the one an edge has by what it joins, or a new one for a record."""

    kind: str
    said: Said
    producer: Mapping[str, str]
    subject: str | None = None
    if_rev: int | None = None
    press: str | None = None
    asked: object = None


@dataclass(frozen=True)
class Kept:
    """What an append came to: the item as the event at `rev` left it. `replayed`: it was there before."""

    item: Item
    rev: int
    replayed: bool


class MapMoved(Exception):
    """The project was written to since the view that a change was made of (`change_own`). Nothing was kept: look again."""


@dataclass(frozen=True)
class Own:
    """One event of OWN_KINDS: what was said at a revision, and when."""

    rev: int
    at: int
    said: Mapping[str, Any]


@dataclass(frozen=True)
class Words:
    """One row that has the words of an erase: where it is, and each field of it. `version`: it is one of the features, and no event. `rests`:
    what the bridge read it from."""

    rev: int
    at: int
    subject: str
    changes: tuple[Change, ...]
    version: bool = False
    rests: tuple[str, ...] = ()


@dataclass(frozen=True)
class Erasable:
    """Each row of a project that has a text, and the state that it was read in: the newest revision, version of the features, and erase."""

    state: tuple[int, int, int]
    found: tuple[Words, ...]


@dataclass(frozen=True)
class Erased:
    number: int
    at: int
    places: int
    marker: str
    everywhere: bool
    replayed: bool


def _new_id(prefix: str) -> str:
    return f"{prefix}-{secrets.token_hex(6)}"


def _digest(value: object) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode("ascii")).hexdigest()


class MapStore:
    """The project map in rack.sqlite. `served` gives the worktree plugin's rows, or None when there is no plugin."""

    def __init__(
        self,
        db: RackDb,
        served: Callable[[], Served],
        *,
        clock: Callable[[], float] = time.time,
        new_id: Callable[[str], str] = _new_id,
        saved: Callable[[str], Iterable[SavedReport]] = lambda _: (),
    ) -> None:
        """`saved`: the project's cited reports (`run_sources.py`)."""
        self.db = db
        self.served = served
        self.saved = saved
        self.clock = clock
        self._pending = Cover()
        self._covers = _Covers()
        self.new_id = new_id

    # ── Projects ──

    def projects(self) -> list[MapProject]:
        """Every enrolled project by its label, those that are off or that moved too: only so can they be put right."""
        with self.db.read() as conn:
            return [_project_of(row) for row in conn.execute("SELECT * FROM map_projects ORDER BY label, id")]

    def known(self, project: str) -> MapProject:
        """An enrolled project, one that is off or that moved too: only for what neither reads it nor adds to it."""
        with self.db.read() as conn:
            return _known(conn, project)

    def standing(self, project: str) -> str | None:
        """Why a project cannot be read now, as a reason of `scope.py`, or None: its repository is what it was."""
        found = self.known(project)
        try:
            self._check_place(found)
        except ScopeRefused as refused:
            return refused.reason
        return None

    def opened(self, project: str) -> MapProject:
        """The project once it may be read: it is enrolled, it is on, and its repository is what it was."""
        found = self.switched_on(project)
        self._check_place(found)
        return found

    def switched_on(self, project: str) -> MapProject:
        """The same without a look at its repository, for a read that asks again half way."""
        return _switched_on(self.known(project))

    def project_at(self, path: str) -> MapProject | None:
        """The project of the repository that holds `path`, one that is off too, or None when nobody can tell."""
        try:
            repository = repository_at(path, self.served())
        except ScopeRefused:
            return None
        with self.db.read() as conn:
            return next((held for held in _holding(conn, repository) if held.repository == repository), None)

    def enroll_project(self, path: str, label: str, *, anew: bool = False) -> MapProject:
        """The project of the repository that holds `path`, made when there is none. Asked again, the same one, as it is.

        Where a project's repository was and another one is now, this is refused as `moved`. `anew` is the operator's word that
        it is another project: the one before keeps its history and has no repository until it is reconciled."""
        repository = repository_at(path, self.served())
        with self._writing() as conn:
            holding = _holding(conn, repository)
            same = next((held for held in holding if held.repository == repository), None)
            if same is not None:
                return same
            if holding and not anew:
                raise ScopeRefused("moved", "a project had its repository here, and it is not the same one")
            if conn.execute("SELECT COUNT(*) FROM map_projects").fetchone()[0] >= MAP_PROJECTS_MAX:
                raise MapRefused("full", f"the map holds {MAP_PROJECTS_MAX} projects, the most it may")
            at = self._now()
            for held in holding:
                _leave(conn, held.id)
                conn.execute(
                    "UPDATE map_projects SET repo_key = NULL, root = NULL, identity = NULL, mark = NULL, rev = rev + 1,"
                    " updated_at = ? WHERE id = ?",
                    (at, held.id),
                )
            project = self.new_id("prj")
            while conn.execute("SELECT 1 FROM map_projects WHERE id = ?", (project,)).fetchone() is not None:
                project = self.new_id("prj")
            check_project({"id": project, "label": label})
            conn.execute(
                "INSERT INTO map_projects (id, label, enabled, rev, repo_key, root, identity, mark, enrolled_at, updated_at)"
                " VALUES (?, ?, 1, 1, ?, ?, ?, ?, ?, ?)",
                (project, label, repository.key, repository.root, repository.identity, repository.mark, at, at),
            )
            _bind(conn, project, repository, at)
            return _known(conn, project)

    def change_project(self, project: str, *, if_rev: int, label: str | None = None, enabled: bool | None = None) -> MapProject:
        """Rename a project, or switch it. One that is off keeps everything and answers nothing."""
        with self._writing() as conn:
            found = _at_rev(_known(conn, project), if_rev)
            now_label = found.label if label is None else label
            now_enabled = found.enabled if enabled is None else enabled
            check_project({"id": project, "label": now_label})
            conn.execute(
                "UPDATE map_projects SET label = ?, enabled = ?, rev = rev + 1, updated_at = ? WHERE id = ?",
                (now_label, int(now_enabled), self._now(), project),
            )
            return _known(conn, project)

    def reconcile_project(self, project: str, path: str, *, if_rev: int) -> MapProject:
        """The operator's word that a project is now the repository that holds `path`, wherever it was before."""
        repository = repository_at(path, self.served())
        with self._writing() as conn:
            found = _at_rev(_known(conn, project), if_rev)
            if found.repository == repository:
                return found
            if any(held.id != project for held in _holding(conn, repository)):
                raise ScopeRefused("taken", "another project is this repository")
            at = self._now()
            _leave(conn, project)
            conn.execute(
                "UPDATE map_projects SET repo_key = ?, root = ?, identity = ?, mark = ?, rev = rev + 1, updated_at = ? WHERE id = ?",
                (repository.key, repository.root, repository.identity, repository.mark, at, project),
            )
            _bind(conn, project, repository, at)
            return _known(conn, project)

    def keys_of(self, project: str) -> list[str]:
        """Every repository key the project has or had. Whose a record with one of them is, `project_of_record` says."""
        with self.db.read() as conn:
            rows = conn.execute("SELECT DISTINCT repo_key FROM map_bindings WHERE project = ? ORDER BY repo_key", (project,))
            return [row["repo_key"] for row in rows]

    def project_of_record(self, repo_key: str | None, at: int) -> str | None:
        """The project that a record of time `at` with this repository key is of, or None: nobody can tell (`unproven_scope`).

        One with no key is of no project, never of the first. A key names a place, and another repository may be there before or
        after this one. So a project has a key only from when it was bound to it until it was last seen there. What is older than
        any binding of the key is its first project's: that is the history the operator enrolled it for."""
        with self.db.read() as conn:
            return project_of_record_in(conn, repo_key, at)

    # ── Events ──

    def append_event(self, project: str, event: MapEvent) -> Kept:
        """Store one thing that was said."""
        return self.append_events(project, [event])[0]

    def append_events(self, project: str, events: Sequence[MapEvent]) -> list[Kept]:
        """Store each of them in turn, or none. A later one may name what an earlier one brought: sources, then records, then
        edges."""
        if len(events) > MAP_BATCH_MAX:
            raise MapRefused("full", f"one write takes at most {MAP_BATCH_MAX} events")
        gone = self._looked_at(project).gone
        with self._writing() as conn:
            _switched_on(_known(conn, project))
            _indexed(conn, project)
            append = _Append(conn, project, self._now(), self.new_id, _hidden(conn, project, gone))
            kept = [append.event(event) for event in events]
            append.finish()
        if append.found_more:
            self._covers.forget()
        return kept

    def observe_run(self, project: str, source: str, cursor: Mapping[str, Any]) -> None:
        """Pin a run's history to a project revision. Only catch_up.py supplies these internal cursors. They take space like any
        other observation but never become records, quotes, or changes to a source that the operator inspected."""
        self.opened(project)
        with self._writing() as conn:
            _switched_on(_known(conn, project))
            _indexed(conn, project)
            subject = f"history-{source}"
            previous = conn.execute(
                "SELECT said FROM map_events WHERE project = ? AND subject = ? ORDER BY rev DESC LIMIT 1", (project, subject)
            ).fetchone()
            digest = _digest(cursor)
            if previous is None or previous["said"] != digest:
                append = _Append(conn, project, self._now(), self.new_id, ())
                append.insert(
                    "history",
                    subject,
                    _BRIDGE,
                    None,
                    None,
                    digest,
                    compact_json({**cursor, "source": source, "observed_at": append.at}),
                    None,
                )
                append.finish()

    def pressed_own(self, project: str, kind: str, *, press: str, asked: object) -> list[Own] | None:
        """All of a kind of OWN_KINDS up to what this press made before, or None: it is a new one. For a change that is checked against
        what may have moved since, so that the same press is not refused for that."""
        gone = self._looked_at(project).gone
        with self.db.read() as conn:
            before = pressed_in(conn, project, _OPERATOR, press, _digest([kind, asked]))
            return _own(conn, project, kind, before, _hidden(conn, project, gone)) if before is not None else None

    def change_own(
        self,
        project: str,
        kind: str,
        change: Callable[[list[Own]], Mapping[str, Any] | None],
        *,
        press: str,
        asked: object,
        if_rev: int | None = None,
    ) -> tuple[list[Own], bool]:
        """Say one more thing of a kind of OWN_KINDS. `change` makes it of all that was said before, or refuses, or answers None: that is so
        already. All of it up to this one, and whether nothing was kept. The same press again is answered with all up to the one that it
        made. `if_rev`: the revision of the view that the change was made of, and `MapMoved` when that is not the newest. Who may: the
        route asks."""
        if kind not in OWN_KINDS:
            raise ValueError(f"{kind!r} is not of the operator alone")
        gone = self._looked_at(project).gone
        with self._writing() as conn:
            _switched_on(_known(conn, project))
            _indexed(conn, project)
            hidden = _hidden(conn, project, gone)
            append = _Append(conn, project, self._now(), self.new_id, hidden)
            digest = _digest([kind, asked])
            before = append.pressed(_OPERATOR, press, digest)
            if before is not None:
                return _own(conn, project, kind, before, hidden), True
            if if_rev is not None and if_rev != append.rev:
                raise MapMoved
            held = _own(conn, project, kind, append.rev, hidden)
            said = change(held)
            if said is None:
                return held, True
            refuse_erased(append.cover, said, _named_by(kind, said))
            quoted = _OWN_QUOTED.get(kind)
            words = {quoted: said[quoted]} if quoted is not None and said[quoted] is not None else None
            body = said if words is None else {**said, **dict.fromkeys(words)}
            append.insert(
                *(kind, kind, _OPERATOR, press, digest, _digest(said), compact_json(body)),
                compact_json(words) if words is not None else None,
            )
            _index(conn, project, append.rev, kind, kind, body)
            append.finish()
            return [*held, Own(append.rev, append.at, said)], False

    def purge_quotes(self, project: str, source: str | None = None) -> int:
        """Remove what the events of a project quote, or only those that cite `source`. How many had a quote. A draft and a card
        go at every version, when any of them rests on `source`, by way of other records too. It works in a project that is off or that
        moved: removing private text waits for nothing."""
        with self._writing() as conn:
            _known(conn, project)
            if source is None:
                return conn.execute("DELETE FROM map_quotes WHERE project = ?", (project,)).rowcount
            _indexed(conn, project)
            return conn.execute(
                f"DELETE FROM map_quotes WHERE project = :project AND rev IN ({_RESTING})", _of(project, [source])
            ).rowcount

    # ── An erase ──

    def cover_of(self, project: str) -> Cover:
        """What was erased from a project, for whatever is answered off the other stores of the rack. It is read once (`_Covers`), so
        an answer of a project with no erase costs nothing more."""
        return self._covers.of(project, lambda: self._cover(project))

    def _cover(self, project: str) -> Cover:
        with self.db.read() as conn:
            return cover_in(conn, project)

    def salt_of(self, project: str) -> str:
        """One for all the erases of a project, so that a text is compared with all of them at once."""
        with self.db.read() as conn:
            row = conn.execute("SELECT salt FROM map_erasures WHERE project = ? LIMIT 1", (project,)).fetchone()
        return row["salt"] if row is not None else secrets.token_hex(16)

    def having(self, project: str, erasure: Erasure) -> Erasable:
        """Every row of a project that has the text of `erasure`, in order. It is read at one moment, with the number that the erase has then."""
        with self.db.read() as conn:
            conn.execute("BEGIN")
            state = _state(conn, project)
            erasure = replace(erasure, number=state[2] + 1)
            return Erasable(state, tuple(row.words for row in _having(conn, project, erasure)))

    def erased_by(self, project: str, press: str, asked: str) -> Erased | None:
        """What a press erased before, or None: it is a new one."""
        with self.db.read() as conn:
            return _erased_by(conn, project, press, asked)

    def erase_text(
        self,
        project: str,
        erasure: Erasure,
        *,
        press: str,
        asked: str,
        held: Erasable,
        renamed: Mapping[str, str],
    ) -> Erased:
        """Put the marker in place of a text in every row that has it and that `erasure` reaches, all of them or none (module note). `state`: what
        the preview of it was made in, and `MapMoved` when something was said since. `renamed`: each digest that was made of the words, with the one that
        the marker gives, so that what the operator made of a link or a notice still is of it. It takes no event and no room, so a full
        store can do it. Who may: the route asks."""
        with self._writing() as conn:
            _switched_on(_known(conn, project))
            before = _erased_by(conn, project, press, asked)
            if before is not None:
                return before
            if (state := _state(conn, project)) != held.state:
                raise MapMoved
            if state[2] >= MAP_ERASURES_MAX:
                raise MapRefused("full", f"a project has at most {MAP_ERASURES_MAX} erases")
            conn.execute("PRAGMA secure_delete = ON")
            number, rows = (
                erasure.number,
                list(_having(conn, project, erasure, [row.rev for row in held.found if not row.version])),
            )
            places = sum(len(row.words.changes) for row in rows)
            conn.execute(
                "INSERT INTO map_erasures (project, number, at, press, asked, salt, digest, tokens, opens, begins, everywhere, places)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    project,
                    number,
                    erasure.at,
                    press,
                    asked,
                    erasure.salt,
                    erasure.digest,
                    erasure.tokens,
                    erasure.opens,
                    compact_json(asdict(erasure.later().begins)),
                    erasure.everywhere,
                    places,
                ),
            )
            if not erasure.everywhere:
                _keep_refs(conn, project, number, erasure.refs)
                _keep_refs(conn, project, number, erasure.spared, spared=True)
            conn.execute("INSERT INTO map_erasing (project, number) VALUES (?, ?)", (project, number))
            for row in rows:
                row.write(conn, project)
            _rename(conn, project, renamed)
            conn.execute("DELETE FROM map_erasing WHERE project = ?", (project,))
        self._covers.forget()
        return Erased(number, erasure.at, places, erasure.marker, erasure.everywhere, replayed=False)

    def clean_erased(self) -> bool:
        """Make the file again when an erase still owes that (module note). False: another program reads it now, or the disk has no room, and it
        stays owed."""
        with self.db.read() as conn:
            owed = conn.execute("SELECT project, number FROM map_erasures WHERE cleaned = 0").fetchall()
        if not owed:
            return True
        try:
            self.db.compact()
            with self.db.write() as conn:
                conn.executemany(
                    "UPDATE map_erasures SET cleaned = 1 WHERE project = ? AND number = ?",
                    [(row["project"], row["number"]) for row in owed],
                )
        except sqlite3.OperationalError:
            return False
        return True

    def as_if(self, erasure: Erasure) -> MapStore:
        """This store as it reads once `erasure` is done. It keeps nothing of what is read through it."""
        return _AsIf(self, erasure)

    def _looked_at(self, project: str) -> _Looked:
        """A project that may be read now, with its index whole, and the reports that are gone (module note). Whatever answers with words
        that are kept comes by here first: a view, and a press that is answered again with what it made."""
        found = self.opened(project)
        with self.db.read() as conn:
            stale = not _is_indexed(conn, project)
        if stale:
            self.rebuild_index(project)
        # Probe each file anew, outside SQLite. Only a deletion or a possible return needs the source's history.
        checked = {}
        for file in self.saved(project):
            there = file.is_there()
            if there is False or file.state in ("missing", "unavailable"):
                checked[file.ref] = there
        if not checked:
            return _Looked(found, [])
        with self.db.read() as conn:
            cited = _cited_reports(conn, project, checked)
        gone, news, due = [], [], []
        for report in cited:
            there = checked[report.ref]
            if there is False and report.since is None:
                news.append({**report.item, "coverage": _REMOVED})
            elif there is False and self._is_due(report):
                due.append(report.ref)
            elif there and report.gone:
                news.append({**report.item, "coverage": _COVERED})
            if there is False or (report.gone and there is None):
                gone.append(report.ref)
        if news:
            self._say_of_reports(project, news)
        if due:
            self._remove_for_good(project, due)
        return _Looked(found, gone)

    def _is_due(self, report: _Report) -> bool:
        """Off the clock as it is. One that was set back only makes it later."""
        return report.since is not None and self._now() - report.since >= KEPT_HIDDEN

    def _say_of_reports(self, project: str, news: list[dict[str, Any]]) -> None:
        """Keep that these reports are gone or back. A store with no room cannot, so what was hidden is never removed for good there."""
        try:
            with self._writing() as conn:
                _switched_on(_known(conn, project))
                _indexed(conn, project)
                append = _Append(conn, project, self._now(), self.new_id, ())
                for item in news:
                    append.event(what_was_read(cast(Item, item)))
                append.finish()
        except MapRefused as refused:
            if refused.code != "full":
                raise

    def _remove_for_good(self, project: str, refs: list[str]) -> None:
        with self.db.read() as conn:
            if not _hidden(conn, project, refs):
                return  # after the purge, leave the writer free
        with self._writing() as conn:
            _indexed(conn, project)
            # Another bridge may have found some of them again.
            due = [report.ref for report in _cited_reports(conn, project, refs) if self._is_due(report)]
            conn.execute(f"DELETE FROM map_quotes WHERE project = :project AND rev IN ({_DERIVED})", _of(project, due))

    # ── Reads ──

    def read_as_of(self, project: str, *, known_at: int | None = None, rev: int | None = None) -> MapView:
        """The project as it was known at a time, at a revision, or now. Asking what is still to come is `ahead`."""
        looked = self._looked_at(project)
        with self.db.read() as conn:
            hidden = _hidden(conn, project, looked.gone)
            newest, last_at = _newest(conn, project)
            # The newest event can be later than the clock, when the clock was set back. It is known all the same.
            read_at = max(self._now(), last_at)
            if (known_at is not None and known_at > read_at) or (rev is not None and rev > newest):
                raise MapRefused("ahead", "that is still to come")
            seen = newest if rev is None else rev
            if known_at is not None:
                then = conn.execute(
                    "SELECT rev FROM map_events WHERE project = ? AND observed_at <= ? ORDER BY observed_at DESC, rev DESC LIMIT 1",
                    (project, known_at),
                ).fetchone()
                seen = min(seen, then["rev"] if then is not None else 0)
        return MapView(self.db, looked.project.wire(), seen, known_at, read_at, hidden, self._pending)

    def rebuild_index(self, project: str) -> int:
        """Make a project's index again from its events, all or nothing: one that is interrupted leaves the index before it. The
        revision it is of."""
        with self._writing() as conn:
            _known(conn, project)
            return _rebuild(conn, project)

    # ── Inside ──

    def _now(self) -> int:
        return int(self.clock())

    def _check_place(self, project: MapProject) -> None:
        if project.repository is None:
            raise ScopeRefused("moved", "another repository took the place of the project's")
        check_repository(project.repository, self.served())

    def _writing(self) -> AbstractContextManager[sqlite3.Connection]:
        return writing(self.db)


class _AsIf(MapStore):
    def __init__(self, store: MapStore, erasure: Erasure) -> None:
        self.__dict__.update(store.__dict__)
        self._pending = Cover((erasure,))

    def cover_of(self, project: str) -> Cover:
        """What is read live is covered with what will be known later, which can be less than what the rows lose now."""
        return Cover((*super().cover_of(project).erasures, *(each.later() for each in self._pending.erasures)))

    def append_events(self, project: str, events: Sequence[MapEvent]) -> list[Kept]:
        return []  # it would keep the marker of an erase that is not done


def project_of_record_in(conn: sqlite3.Connection, repo_key: str | None, at: int) -> str | None:
    """`MapStore.project_of_record` inside a transaction."""
    if repo_key is None:
        return None
    rows = conn.execute("SELECT project, at, left_at FROM map_bindings WHERE repo_key = ? ORDER BY seq", (repo_key,))
    held = {
        row["project"]
        for place, row in enumerate(rows)
        if (place == 0 or at >= row["at"]) and (row["left_at"] is None or at <= row["left_at"])
    }
    return held.pop() if len(held) == 1 else None


@contextmanager
def writing(db: RackDb) -> Iterator[sqlite3.Connection]:
    """A transaction in which a disk with no room is a refusal."""
    try:
        with db.write() as conn:
            yield conn
    except sqlite3.OperationalError as error:
        if "full" not in str(error):  # SQLITE_FULL: Python 3.10 has no code on the error
            raise
        raise MapRefused("full", "the disk has no room") from None


class SavedReport(Protocol):
    """A report of a step, where the rack saved it. `is_there`: False once it was deleted, and None where nobody can say."""

    @property
    def ref(self) -> str: ...

    @property
    def state(self) -> str: ...

    def is_there(self) -> bool | None: ...


@dataclass(frozen=True)
class MapView:
    """A project at one revision, whatever is said later. An id that is not in it is only left out: whether another project has
    it, or it came later, is not said. It is for one request: only `read_as_of` looks at the switch and the repository."""

    db: RackDb = field(repr=False)
    project: ProjectRef
    rev: int
    known_at: int | None
    read_at: int
    #: The revisions whose quotes nobody is shown now: a report that they rest on is gone.
    hidden: frozenset[int] = field(default=frozenset(), repr=False)
    #: An erase that is only looked at (`MapStore.as_if`). What was erased is not in the rows any more.
    pending: Cover = field(default=Cover(), repr=False)

    def _item(self, row: sqlite3.Row) -> Item:
        item = _item(row, self.hidden)
        return self.pending.item(item, (item["id"],)) if self.pending.erasures else item

    def observations(self) -> Iterator[tuple[int, str, dict[str, Any]]]:
        """Every version in this view, including run cursors, with only the quotes still held."""
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT e.rev, e.kind, e.body, q.quotes FROM map_events e"
                " LEFT JOIN map_quotes q ON q.project = e.project AND q.rev = e.rev"
                f" WHERE e.project = ? AND e.rev <= ? AND e.kind NOT IN {_LISTED} ORDER BY e.rev",
                (self.project["id"], self.rev, compact_json(OWN_KINDS)),
            )
            for row in rows:
                yield row["rev"], row["kind"], cast("dict[str, Any]", self._item(row))

    def own(self, kind: str) -> list[Own]:
        """What the operator said of a kind of OWN_KINDS up to this revision, the first thing first. For the operator alone."""
        with self.db.read() as conn:
            said = _own(conn, self.project["id"], kind, self.rev, self.hidden)
        return (
            [replace(each, said=self.pending.item(each.said, (_named_by(kind, each.said),))) for each in said]
            if self.pending.erasures
            else said
        )

    def versions(self, refs: Collection[str]) -> Iterator[tuple[int, int, Item]]:
        """Every version of these sources, records and links up to this revision, the newest first: its revision, when it was observed, and it."""
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT e.rev, e.kind, e.observed_at, e.body, q.quotes FROM json_each(?) j"
                " CROSS JOIN map_events e ON e.project = ? AND e.subject = j.value"
                " LEFT JOIN map_quotes q ON q.project = e.project AND q.rev = e.rev WHERE e.rev <= ? ORDER BY e.rev DESC",
                (_listed(refs), self.project["id"], self.rev),
            )
            for row in rows:
                yield row["rev"], row["observed_at"], self._item(row)

    def current(self) -> Iterator[dict[str, Any]]:
        """Each current source, record and link, newest first. No page cut before an audience has been applied."""
        with self.db.read() as conn:
            rows = conn.execute(
                f"{_ITEMS} WHERE i.project = ? AND i.rev <= ? AND {_SEEN} ORDER BY i.rev DESC",
                (self.project["id"], self.rev, self.rev),
            )
            for row in rows:
                yield cast("dict[str, Any]", self._item(row))

    def records(self, *, limit: int = MAP_PAGE_DEFAULT, before: int | None = None) -> tuple[list[Record], int | None]:
        """Its records, newest first, and the cursor of the next page."""
        return self._page(f"{_A_RECORD} AND {_SEEN}", (self.rev,), limit, before)

    def history(
        self, record: str, *, limit: int = MAP_PAGE_DEFAULT, before: int | None = None
    ) -> tuple[list[Record], int | None]:
        """One record at each revision, newest first."""
        if node_kind(record) == "source":
            return [], None
        return self._page("i.subject = ?", (record,), limit, before)

    def items(self, ids: Collection[str]) -> dict[str, SourceRef | Record]:
        """What it holds of these sources and records, by id."""
        with self.db.read() as conn:
            # `+`: SQLite would else walk every revision up to this one, and not the index on `subject`.
            rows = conn.execute(
                f"{_ITEMS} WHERE i.project = ? AND +i.rev <= ? AND i.subject IN {_LISTED} AND i.kind <> 'edge' AND {_SEEN}",
                (self.project["id"], self.rev, _listed(ids), self.rev),
            ).fetchall()
        return {row["subject"]: cast("SourceRef | Record", self._item(row)) for row in rows}

    def version(self, ref: str) -> int | None:
        """The project's revision at which this source or record became what the view shows of it, or None: it is not in it. A
        source says it nowhere else."""
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT rev FROM map_index WHERE project = ? AND +rev <= ? AND subject = ? AND kind <> 'edge' ORDER BY rev DESC LIMIT 1",
                (self.project["id"], self.rev, ref),
            ).fetchone()
        return row["rev"] if row is not None else None

    def edges(self, ids: Collection[str], *, known_only: bool = False) -> tuple[list[Edge], bool]:
        """The edges with an end in these ids, newest first, and whether there are more than MAP_REPLY_MAX."""
        known = " AND m.known = 1" if known_only else ""
        joined = " UNION ".join(
            f"SELECT m.rev FROM json_each(?) j CROSS JOIN map_index m ON m.project = ? AND m.{end} = j.value{known}"
            for end in ("from_id", "to_id")
        )
        project, listed = self.project["id"], _listed(ids)
        with self.db.read() as conn:
            rows = conn.execute(
                f"{_ITEMS} WHERE i.project = ? AND i.rev <= ? AND i.rev IN ({joined}) AND {_SEEN} ORDER BY i.rev DESC LIMIT ?",
                (project, self.rev, listed, project, listed, project, self.rev, MAP_REPLY_MAX + 1),
            ).fetchall()
        return [cast(Edge, self._item(row)) for row in rows[:MAP_REPLY_MAX]], len(rows) > MAP_REPLY_MAX

    def citing(self, ref: str, *, limit: int = MAP_PAGE_DEFAULT, before: int | None = None) -> tuple[list[Record], int | None]:
        """The records whose evidence or origin is `ref`, newest first."""
        cites = "i.rev IN (SELECT rev FROM map_index_cites WHERE project = ? AND ref = ?)"
        return self._page(f"{_A_RECORD} AND {cites} AND {_SEEN}", (self.project["id"], ref, self.rev), limit, before)

    def cited_by(self, refs: Collection[str]) -> tuple[list[str], bool]:
        """The ids of the records whose evidence or origin is one of `refs`, the newest first, and whether there are more than
        MAP_REPLY_MAX."""
        cites = "SELECT m.rev FROM json_each(?) j CROSS JOIN map_index_cites m ON m.project = ? AND m.ref = j.value"
        project = self.project["id"]
        with self.db.read() as conn:
            rows = conn.execute(
                f"SELECT i.subject FROM map_index i WHERE i.project = ? AND i.rev <= ? AND i.rev IN ({cites}) AND {_A_RECORD}"
                f" AND {_SEEN} ORDER BY i.rev DESC LIMIT ?",
                (project, self.rev, _listed(refs), project, self.rev, MAP_REPLY_MAX + 1),
            ).fetchall()
        return [row["subject"] for row in rows[:MAP_REPLY_MAX]], len(rows) > MAP_REPLY_MAX

    def results_touched(self, since: int) -> list[str]:
        """The results that the map learned something new of from `since` on: of the result itself, of a link of it, of what it cites, or
        of a link of that. The newest first, and never more than MAP_SEARCH_LOOK_MAX."""
        project = self.project["id"]
        with self.db.read() as conn:
            rows = conn.execute(
                "WITH new AS (SELECT i.subject, i.kind, i.from_id, i.to_id FROM map_index i WHERE i.project = ? AND i.rev <= ?"
                " AND i.rev >= (SELECT MIN(rev) FROM map_events WHERE project = ? AND observed_at >= ?)),"
                " named(ref) AS (SELECT subject FROM new WHERE kind <> 'edge' UNION SELECT from_id FROM new WHERE kind = 'edge'"
                " UNION SELECT to_id FROM new WHERE kind = 'edge')"
                " SELECT i.subject FROM map_index i WHERE i.project = ? AND i.rev <= ? AND i.kind = 'result'"
                f" AND {_SEEN} AND (i.subject IN (SELECT ref FROM named) OR i.rev IN (SELECT c.rev FROM named"
                " CROSS JOIN map_index_cites c ON c.project = ? AND c.ref = named.ref)) ORDER BY i.rev DESC LIMIT ?",
                (project, self.rev, project, since, project, self.rev, self.rev, project, MAP_SEARCH_LOOK_MAX),
            ).fetchall()
        return [row["subject"] for row in rows]

    def _page(self, among: str, args: tuple[object, ...], limit: int, before: int | None) -> tuple[list[Record], int | None]:
        if not 1 <= limit <= MAP_PAGE_MAX:
            raise ValueError(f"a page has 1 to {MAP_PAGE_MAX} records")
        last = self.rev if before is None else min(self.rev, before - 1)
        with self.db.read() as conn:
            rows = conn.execute(
                f"{_ITEMS} WHERE i.project = ? AND i.rev <= ? AND {among} ORDER BY i.rev DESC LIMIT ?",
                (self.project["id"], last, *args, limit + 1),
            ).fetchall()
        records = [cast(Record, self._item(row)) for row in rows[:limit]]
        return records, records[-1]["rev"] if len(rows) > limit else None


# ── Rows ──────────────────────────────────────────────────────────────────────────────────────────────────────────

#: Every version of an item, with its quotes while they are there.
_ITEMS = (
    "SELECT i.subject, i.rev, i.kind, e.producer, e.asked, e.said, e.body, q.quotes FROM map_index i"
    " JOIN map_events e ON e.project = i.project AND e.rev = i.rev"
    " LEFT JOIN map_quotes q ON q.project = i.project AND q.rev = i.rev"
)
# A `CROSS JOIN` here has SQLite start at its left side: left to choose, it walks a whole project first.
#: Of the versions up to a revision, the one that was the item then.
_SEEN = "(i.until IS NULL OR i.until > ?)"
_A_RECORD = "i.kind NOT IN ('source', 'edge')"
#: Any number of ids as one argument, a JSON list: an older SQLite takes no more than 999 arguments.
_LISTED = "(SELECT value FROM json_each(?))"


#: The revisions whose quotes go with a source: what cites it, and each version of an idea or a result that rests on it by way of anything.
_RESTING = (
    "WITH RECURSIVE roots(ref) AS (SELECT value FROM json_each(:sources)), resting(ref) AS (SELECT ref FROM roots UNION"
    " SELECT i.subject FROM resting CROSS JOIN map_index_cites c ON c.project = :project AND c.ref = resting.ref"
    " CROSS JOIN map_index i ON i.project = c.project AND i.rev = c.rev)"
    " SELECT rev FROM map_index_cites WHERE project = :project AND ref IN (SELECT ref FROM roots) UNION"
    " SELECT i.rev FROM resting CROSS JOIN map_index i ON i.project = :project AND i.subject = resting.ref"
    " WHERE i.kind IN ('idea', 'result')"
)
#: Those of them that still have a quote, but for what the bridge itself says of a result: that its report is gone.
_DERIVED = (
    "SELECT q.rev FROM map_quotes q JOIN map_events e ON e.project = q.project AND e.rev = q.rev"
    f" WHERE q.project = :project AND q.rev IN ({_RESTING})"
    " AND NOT (e.kind = 'result' AND e.producer = 'bridge' AND json_extract(q.quotes, '$.card') IS NULL)"
)


#: How long what rests on a report that is gone is only hidden (module note).
KEPT_HIDDEN = 24 * 60 * 60
_REMOVED, _COVERED = {"state": "missing", "reason": "removed"}, {"state": "covered", "reason": None}


@dataclass(frozen=True)
class _Report:
    """A report that something cites, as the map last had it. `gone`: it was deleted, and nobody has seen it since. `since`: when that
    was first said, or None when the last that was said of it is something else."""

    ref: str
    item: dict[str, Any]
    gone: bool
    since: int | None


@dataclass(frozen=True)
class _Looked:
    project: MapProject
    gone: list[str]


def _cited_reports(conn: sqlite3.Connection, project: str, refs: Collection[str]) -> list[_Report]:
    """Read back through the current absence only. Unavailable leaves the last definite state in force but
    interrupts the clock for permanent removal. The first other state settles both questions."""
    rows = conn.execute(
        "WITH RECURSIVE recent(subject, rev, observed_at, body, state) AS ("
        " SELECT i.subject, i.rev, e.observed_at, e.body, json_extract(e.body, '$.coverage.state')"
        " FROM json_each(:sources) j"
        " CROSS JOIN map_index i ON i.project = :project AND i.subject = j.value AND i.until IS NULL"
        " CROSS JOIN map_events e ON e.project = i.project AND e.rev = i.rev UNION ALL"
        " SELECT e.subject, e.rev, e.observed_at, e.body, r.state FROM recent r CROSS JOIN map_events e"
        " ON e.project = :project AND e.rev = (SELECT MAX(rev) FROM map_events"
        " WHERE project = :project AND subject = r.subject AND rev < r.rev)"
        " WHERE json_extract(r.body, '$.coverage.state') = r.state"
        " AND (r.state = 'unavailable' OR json_extract(r.body, '$.coverage.reason') = 'removed'))"
        " SELECT * FROM recent ORDER BY rev",
        _of(project, refs),
    )
    said: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for row in rows:
        said.setdefault(row["subject"], []).append((row["observed_at"], json.loads(row["body"])))
    return [_report(ref, versions) for ref, versions in said.items()]


def _report(ref: str, versions: list[tuple[int, dict[str, Any]]]) -> _Report:
    newest_first = [(at, item["coverage"]) for at, item in reversed(versions)]
    last = next((coverage for _at, coverage in newest_first if coverage["state"] != "unavailable"), None)
    since = None
    for at, coverage in newest_first:
        if coverage != _REMOVED:
            break
        since = at
    return _Report(ref, versions[-1][1], last == _REMOVED, since)


def _hidden(conn: sqlite3.Connection, project: str, gone: Collection[str]) -> frozenset[int]:
    """The revisions that rest on one of these reports and still have what they quote."""
    if not gone:
        return frozenset()
    return frozenset(row["rev"] for row in conn.execute(_DERIVED, _of(project, gone)))


def _of(project: str, sources: Collection[str]) -> dict[str, str]:
    return {"project": project, "sources": compact_json(list(sources))}


def _listed(ids: Collection[str]) -> str:
    wanted = list(dict.fromkeys(ids))
    if len(wanted) > MAP_REPLY_MAX:
        raise ValueError(f"at most {MAP_REPLY_MAX} ids at once")
    return compact_json(wanted)


def pressed_in(conn: sqlite3.Connection, project: str, producer: str, press: str, asked: str | None) -> int | None:
    """The revision that a press made before, or None: it is a new one."""
    if not FINDING_SUBMISSION_ID_RE.fullmatch(press):
        raise MapInvalid("press", "is malformed")
    row = conn.execute(
        "SELECT rev, asked FROM map_events WHERE project = ? AND producer = ? AND press = ?", (project, producer, press)
    ).fetchone()
    if row is None:
        return None
    if row["asked"] != asked:
        raise MapRefused("press_conflict", "this press was used for something else")
    return cast(int, row["rev"])


def _own(conn: sqlite3.Connection, project: str, kind: str, rev: int, hidden: Collection[int]) -> list[Own]:
    rows = conn.execute(
        "SELECT e.rev, e.observed_at, e.body, q.quotes FROM map_events e LEFT JOIN map_quotes q ON q.project = e.project AND q.rev = e.rev"
        " WHERE e.project = ? AND e.subject = ? AND e.rev <= ? ORDER BY e.rev",
        (project, kind, rev),
    )
    return [Own(row["rev"], row["observed_at"], {**json.loads(row["body"]), **_quotes(row, hidden)}) for row in rows]


def _item(row: sqlite3.Row, hidden: Collection[int]) -> Item:
    item = json.loads(row["body"])
    if row["kind"] != "source":  # a source has a revision of its own bytes, and none of the project's
        item["rev"] = row["rev"]
    return cast(Item, {**item, **_quotes(row, hidden)})


def _quotes(row: sqlite3.Row, hidden: Collection[int]) -> dict[str, Any]:
    """What a version still quotes, as far as it may be shown."""
    return json.loads(row["quotes"]) if row["quotes"] is not None and row["rev"] not in hidden else {}


def _project_of(row: sqlite3.Row) -> MapProject:
    bound = row["repo_key"] is not None
    repository = Repository(row["repo_key"], row["root"], row["identity"], row["mark"]) if bound else None
    enabled = bool(row["enabled"])
    return MapProject(row["id"], row["label"], enabled, row["rev"], repository, row["enrolled_at"], row["updated_at"])


def _known(conn: sqlite3.Connection, project: str) -> MapProject:
    row = conn.execute("SELECT * FROM map_projects WHERE id = ?", (project,)).fetchone()
    if row is None:
        raise MapRefused("unknown_project", "no such project is enrolled")
    return _project_of(row)


def switched_on_in(conn: sqlite3.Connection, project: str) -> MapProject:
    """`MapStore.switched_on` inside a write, so that no switch can change between the question and the row."""
    return _switched_on(_known(conn, project))


def _switched_on(project: MapProject) -> MapProject:
    if not project.enabled:
        raise MapRefused("off", "the map of this project is off")
    return project


def _at_rev(project: MapProject, if_rev: int) -> MapProject:
    if project.rev != if_rev:
        raise MapRefused("stale_rev", "the project's settings have changed", project)
    return project


def _holding(conn: sqlite3.Connection, repository: Repository) -> list[MapProject]:
    """The projects that have this repository's key or its git directory. Two only when a key now names another directory."""
    rows = conn.execute("SELECT * FROM map_projects WHERE repo_key = ? OR identity = ?", (repository.key, repository.identity))
    return [_project_of(row) for row in rows]


def _bind(conn: sqlite3.Connection, project: str, repository: Repository, at: int) -> None:
    conn.execute(
        "INSERT INTO map_bindings (project, repo_key, root, at) VALUES (?, ?, ?, ?)",
        (project, repository.key, repository.root, at),
    )


def _leave(conn: sqlite3.Connection, project: str) -> None:
    """End the binding of a project at the last time its repository was seen to be there: an append looks at it first."""
    conn.execute(
        "UPDATE map_bindings SET left_at = MAX(at, ?) WHERE project = ? AND left_at IS NULL", (_newest(conn, project)[1], project)
    )


def _newest(conn: sqlite3.Connection, project: str) -> tuple[int, int]:
    """The revision of the project, and when it came. 0 and 0: nothing was ever said."""
    row = conn.execute(
        "SELECT rev, observed_at FROM map_events WHERE project = ? ORDER BY rev DESC LIMIT 1", (project,)
    ).fetchone()
    return (row["rev"], row["observed_at"]) if row is not None else (0, 0)


# ── What was erased ───────────────────────────────────────────────────────────────────────────────────────────────


def cover_in(conn: sqlite3.Connection, project: str) -> Cover:
    """`MapStore.cover_of` inside a transaction."""
    rows = conn.execute("SELECT * FROM map_erasures WHERE project = ? ORDER BY number", (project,)).fetchall()
    if not rows:
        return Cover()
    refs: dict[tuple[int, int], set[str]] = {}
    for row in conn.execute("SELECT number, spared, ref FROM map_erased_refs WHERE project = ?", (project,)):
        refs.setdefault((row["number"], row["spared"]), set()).add(row["ref"])
    return Cover(
        tuple(
            Erasure(
                row["number"],
                row["at"],
                row["salt"],
                row["digest"],
                row["tokens"],
                row["opens"],
                bool(row["everywhere"]),
                frozenset(refs.get((row["number"], 0), ())),
                frozenset(refs.get((row["number"], 1), ())),
                _begins_of(json.loads(row["begins"])),
            )
            for row in rows
        )
    )


def _begins_of(kept: Mapping[str, Any]) -> Begins:
    starts, heads = (tuple((tokens, digest) for tokens, digest in kept[name]) for name in ("starts", "heads"))
    stem, core = (tuple(row) if (row := kept.get(name)) is not None else None for name in ("stem", "core"))
    return Begins(starts, heads, stem, core)


class _Covers:
    """What was erased from each project, kept in memory: the bridge is the one program that erases. Whoever changes it says so
    (`forget`), and what was read before that is not kept."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._held: dict[str, Cover] = {}
        self._times = 0

    def of(self, project: str, read: Callable[[], Cover]) -> Cover:
        held = self._held.get(project)
        if held is not None:
            return held
        times = self._times
        cover = read()
        with self._lock:
            if times == self._times:
                self._held[project] = cover
        return cover

    def forget(self) -> None:
        with self._lock:
            self._times += 1
            self._held.clear()


def refuse_erased(cover: Cover, said: object, ref: str) -> None:
    """Refuse what somebody writes with an erased text in it, with the time and the number of that erase and no word (module note). `ref`: what it is of."""
    for each in cover.erasures:
        if Cover((each,)).item(said, (ref,)) != said:
            raise MapRefused(
                "invalid",
                f"a text in this was erased on {each.when} (#{each.number}), so the map does not take it: say it without that",
            )


def _keep_refs(conn: sqlite3.Connection, project: str, number: int, refs: Iterable[str], *, spared: bool = False) -> None:
    conn.executemany(
        "INSERT OR IGNORE INTO map_erased_refs (project, number, ref, spared) VALUES (?, ?, ?, ?)",
        [(project, number, ref, spared) for ref in sorted(refs)],
    )


def _erased_by(conn: sqlite3.Connection, project: str, press: str, asked: str) -> Erased | None:
    row = conn.execute("SELECT * FROM map_erasures WHERE project = ? AND press = ?", (project, press)).fetchone()
    if row is None:
        return None
    if row["asked"] != asked:
        raise MapRefused("press_conflict", "this press was used for something else")
    (made,) = (each for each in cover_in(conn, project).erasures if each.number == row["number"])
    return Erased(made.number, made.at, row["places"], made.marker, made.everywhere, replayed=True)


def _state(conn: sqlite3.Connection, project: str) -> tuple[int, int, int]:
    row = conn.execute(
        "SELECT (SELECT COALESCE(MAX(rev), 0) FROM map_events WHERE project = :project),"
        " (SELECT COALESCE(MAX(version), 0) FROM map_feature_versions WHERE project = :project),"
        " (SELECT COALESCE(MAX(number), 0) FROM map_erasures WHERE project = :project)",
        {"project": project},
    ).fetchone()
    return row[0], row[1], row[2]


@dataclass(frozen=True)
class _Erasing:
    """A row with the words of an erase, and each of its columns without them."""

    words: Words
    body: str
    quotes: str | None

    def write(self, conn: sqlite3.Connection, project: str) -> None:
        if self.words.version:
            conn.execute(
                "UPDATE map_feature_versions SET rules = ? WHERE project = ? AND version = ?",
                (self.body, project, self.words.rev),
            )
            return
        conn.execute(
            "UPDATE map_events SET body = ?, bytes = ? WHERE project = ? AND rev = ?",
            (self.body, utf8_bytes(self.body), project, self.words.rev),
        )
        if self.quotes is not None:
            conn.execute(
                "UPDATE map_quotes SET quotes = ?, bytes = ? WHERE project = ? AND rev = ?",
                (self.quotes, utf8_bytes(self.quotes), project, self.words.rev),
            )


#: Whether a text may have the erased one: a part of a word of each form of it, or of the first ones and an ellipsis.
_HAS = (
    "(instr(lower({text}), :first) AND instr(lower({text}), :second) AND {text} GLOB :shape"
    " AND (EXISTS (SELECT 1 FROM json_each(:words) w WHERE instr(lower({text}), w.value))"
    " OR instr({text}, :dots) OR instr({text}, '...')))"
)


def _having(conn: sqlite3.Connection, project: str, erasure: Erasure, revs: Collection[int] | None = None) -> Iterator[_Erasing]:
    """The rows that have the text or a cut copy of it where `erasure` reaches, with a word of each to find them by. A quote that is only hidden now
    has it too."""
    cover = Cover((erasure,))
    words = compact_json(sorted(compact_json(hint)[1:-1] for hint in erasure.hints))
    first, second = (compact_json(sought(erasure.row[at : at + 1])[0])[1:-1] for at in (0, 1))
    shape = "*" if first or second else sought(erasure.row[:2])[1]
    like = {"project": project, "words": words, "first": first, "second": second, "shape": shape, "dots": "…"}
    only = "" if revs is None else f" AND e.rev IN {_LISTED}".replace("?", ":revs")
    like |= {} if revs is None else {"revs": compact_json(list(revs))}
    rows = conn.execute(
        "SELECT e.rev, e.observed_at AS at, e.subject, e.kind, e.producer, e.body, q.quotes FROM map_events e"
        " LEFT JOIN map_quotes q ON q.project = e.project AND q.rev = e.rev WHERE e.project = :project"
        f" AND ({_HAS.format(text='e.body')} OR {_HAS.format(text='q.quotes')}){only} ORDER BY e.rev",
        like,
    ).fetchall()
    versions = conn.execute(
        "SELECT version AS rev, at, 'features' AS subject, 'features' AS kind, '' AS producer, rules AS body, NULL AS quotes FROM map_feature_versions"
        f" WHERE project = :project AND {_HAS.format(text='rules')} ORDER BY version",
        like,
    ).fetchall()
    for row in (*rows, *versions):
        body = json.loads(row["body"])
        ref = row["subject"] if row["kind"] not in _NOT_INDEXED else _named_by(row["kind"], body)
        rests = tuple(body.get("evidence", ())) if row["producer"] == _BRIDGE else ()
        changes: list[Change] = []
        made = []
        for text in (row["body"], row["quotes"]):
            before = json.loads(text) if text is not None else None
            after = cover.item(before, (ref,))
            found = list(changes_in(before, after, ref))
            changes += found
            made.append(compact_json(after) if found else text)
        if changes:
            yield _Erasing(
                Words(row["rev"], row["at"], row["subject"], tuple(changes), row["kind"] == "features", rests), made[0], made[1]
            )


def _named_by(kind: str, said: Mapping[str, Any]) -> str:
    """What a thing that the operator said is of. The reason of a change of the goals is of the first goal that it touched."""
    goals = said.get("goals") or ()
    return cast(
        str,
        said.get("proposal")
        or said.get("case")
        or next((goal["id"] for goal in goals), None)
        or (said.get("order") or [kind])[0],
    )


def _rename(conn: sqlite3.Connection, project: str, renamed: Mapping[str, str]) -> None:
    for before, after in renamed.items():
        conn.execute("UPDATE map_link_events SET link = ? WHERE project = ? AND link = ?", (after, project, before))
        conn.execute("UPDATE map_digest_receipts SET outcome = ? WHERE project = ? AND outcome = ?", (after, project, before))
    for row in conn.execute(
        f"SELECT rev, body FROM map_events WHERE project = ? AND subject IN {_LISTED}",
        (project, compact_json(["revisits", "proposals"])),
    ).fetchall():
        made = row["body"]
        for before in re.findall(r"[0-9a-f]{64}", row["body"]) if renamed else ():
            made = made.replace(before, renamed.get(before, before))
        if made != row["body"]:
            conn.execute("UPDATE map_events SET body = ? WHERE project = ? AND rev = ?", (made, project, row["rev"]))


# ── The index ─────────────────────────────────────────────────────────────────────────────────────────────────────


def _is_indexed(conn: sqlite3.Connection, project: str) -> bool:
    # One statement: between two, an append would make a good index look old.
    found = conn.execute(
        "SELECT 1 FROM map_index_state WHERE project = ? AND version = ?"
        " AND rev = (SELECT COALESCE(MAX(rev), 0) FROM map_events WHERE project = ?)",
        (project, INDEX_VERSION, project),
    ).fetchone()
    return found is not None


def _indexed(conn: sqlite3.Connection, project: str) -> None:
    """Have the index there, inside the caller's transaction."""
    if not _is_indexed(conn, project):
        _rebuild(conn, project)


def _rebuild(conn: sqlite3.Connection, project: str) -> int:
    for table in ("map_index_cites", "map_index", "map_index_state"):
        conn.execute(f"DELETE FROM {table} WHERE project = ?", (project,))
    rev = 0
    for row in conn.execute("SELECT rev, subject, kind, body FROM map_events WHERE project = ? ORDER BY rev", (project,)):
        rev = row["rev"]
        _index(conn, project, rev, row["subject"], row["kind"], json.loads(row["body"]))
    _index_is_of(conn, project, rev)
    return rev


def _index_is_of(conn: sqlite3.Connection, project: str, rev: int) -> None:
    conn.execute("INSERT OR REPLACE INTO map_index_state (project, version, rev) VALUES (?, ?, ?)", (project, INDEX_VERSION, rev))


def _index(conn: sqlite3.Connection, project: str, rev: int, subject: str, kind: str, body: Mapping[str, Any]) -> None:
    """Index one event. What it adds follows from the event and those before it, and from nothing else."""
    if kind in _NOT_INDEXED:
        if kind in _OWN_QUOTED:  # nothing to open, but what its words were made of takes them along
            _index_cites(conn, project, rev, body["cites"])
        return
    conn.execute("UPDATE map_index SET until = ? WHERE project = ? AND subject = ? AND until IS NULL", (rev, project, subject))
    known = int(body["standing"] != "suggested") if kind == "edge" else None
    conn.execute(
        "INSERT INTO map_index (project, rev, subject, kind, relation, from_id, to_id, known) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (project, rev, subject, kind, body.get("relation"), body.get("from_id"), body.get("to_id"), known),
    )
    _index_cites(conn, project, rev, _cited(body))


def _index_cites(conn: sqlite3.Connection, project: str, rev: int, refs: Iterable[str]) -> None:
    conn.executemany("INSERT INTO map_index_cites (project, ref, rev) VALUES (?, ?, ?)", [(project, ref, rev) for ref in refs])


def _cited(body: Mapping[str, Any]) -> set[str]:
    """What an item rests on: its evidence, and where an idea was found."""
    return {ref for ref in (*body.get("evidence", ()), body.get("origin")) if ref is not None}


# ── An append ─────────────────────────────────────────────────────────────────────────────────────────────────────


class _Append:
    """The events of one transaction, one after the other. The index is of the newest revision when it starts."""

    def __init__(
        self, conn: sqlite3.Connection, project: str, now: int, new_id: Callable[[str], str], hidden: Collection[int]
    ) -> None:
        """`hidden`: the revisions whose quotes are not answered with (module note)."""
        self.conn = conn
        self.hidden = hidden
        self.project = project
        self.new_id = new_id
        self.rev, last_at = _newest(conn, project)
        self.first = self.rev
        self.at = max(now, last_at)
        self.bytes = self._sum(" WHERE project = ?", project)
        self.all_bytes = self._sum("")
        self.sent: dict[str, int] = {}
        self.cover = cover_in(conn, project)
        self.found_more = False  # a thing that an erase did not know yet has its text

    def finish(self) -> None:
        if self.rev > self.first:
            _index_is_of(self.conn, self.project, self.rev)

    def event(self, event: MapEvent) -> Kept:
        producer = _producer(event.producer)
        if producer != _BRIDGE and (event.press is None or (event.if_rev is None and event.subject is not None)):
            raise ValueError("an event that is not the bridge's has its press, and the revision that it changes")
        asked = _digest([event.kind, event.asked]) if event.press is not None else None
        if event.press is not None:
            before = self.pressed(producer, event.press, asked)
            if before is not None:
                return self._kept(before)
        subject = self._subject(event)
        current = self._current(subject)
        self._check_rev(event, current)
        if current is None and callable(event.said):
            raise MapRefused("unknown_ref", "no such thing is in this project")
        said = event.said(_item(current, self.hidden)) if current is not None and callable(event.said) else event.said
        item = {**cast("Mapping[str, Any]", said), "id": subject, "project": self.project}
        digest = _digest({name: value for name, value in item.items() if name not in ("rev", "observed_at", "latest")})
        if current is not None and not _may_change(producer, current["producer"]):
            if producer == _BRIDGE and event.if_rev is None:
                return Kept(_item(current, self.hidden), current["rev"], replayed=True)
            raise MapRefused("not_operator", "only the operator changes what somebody else said")
        if current is not None and producer == _BRIDGE and event.press is None and current["said"] == digest:
            return Kept(_item(current, self.hidden), current["rev"], replayed=True)
        return self._keep(
            event, producer, asked, digest, self._stamped(event.kind, self._without_erased(event, producer, item)), current
        )

    def _without_erased(self, event: MapEvent, producer: str, item: dict[str, Any]) -> dict[str, Any]:
        """The item, or the refusal of it, when there is an erased text in it (module note). What the bridge read is also of the sources that
        it was read from. What it only changes was looked at when it was said."""
        if producer != _BRIDGE:
            refuse_erased(self.cover, item, item["id"])
        if producer != _BRIDGE or callable(event.said):
            return item
        refs = (item["id"], *item.get("evidence", ()))
        for each in self.cover.erasures:
            if not each.everywhere and item["id"] not in each.refs and Cover((each,)).item(item, refs) != item:
                _keep_refs(self.conn, self.project, each.number, [item["id"]])
                self.found_more = True
        return self.cover.item(item, refs)

    # ── What there is ──

    def pressed(self, producer: str, press: str, asked: str | None) -> int | None:
        """The revision that this press made before, or None: it is a new one."""
        return pressed_in(self.conn, self.project, producer, press, asked)

    def _kept(self, rev: int) -> Kept:
        row = self.conn.execute(f"{_ITEMS} WHERE i.project = ? AND i.rev = ?", (self.project, rev)).fetchone()
        return Kept(_item(row, self.hidden), rev, replayed=True)

    def _subject(self, event: MapEvent) -> str:
        """The id of what is said: the one that is given, the one an edge has by what it joins, or a new one for a record."""
        said = {} if callable(event.said) else event.said
        given = event.subject if event.subject is not None else said.get("id")
        if said.get("id", given) != given:
            raise MapInvalid(f"{event.kind}.id", "is the id of what is changed")
        if said.get("project", self.project) != self.project:
            raise MapInvalid(f"{event.kind}.project", "is the project that is written to")
        if given is None:
            if event.kind in _RECORD_KINDS:
                return self._new_subject(event.kind)
            if event.kind == "edge":
                names = [said.get(name) for name in ("relation", "from_id", "to_id")]
                if not all(isinstance(name, str) for name in names):
                    raise MapInvalid("edge", "has a relation and two ends")
                return edge_id(self.project, *cast("list[str]", names))
        if not isinstance(given, str):
            raise MapInvalid(f"{event.kind}.id", "is malformed")
        return given

    def _new_subject(self, kind: str) -> str:
        made = self.new_id(kind)
        while self._current(made) is not None:
            made = self.new_id(kind)
        return made

    def _current(self, subject: str) -> sqlite3.Row | None:
        return cast(
            "sqlite3.Row | None",
            self.conn.execute(
                f"{_ITEMS} WHERE i.project = ? AND i.subject = ? AND i.until IS NULL", (self.project, subject)
            ).fetchone(),
        )

    def _check_rev(self, event: MapEvent, current: sqlite3.Row | None) -> None:
        if event.if_rev is None and _producer(event.producer) == _BRIDGE:
            return
        wanted = event.if_rev or 0
        if current is None and wanted:
            raise MapRefused("unknown_ref", "no such thing is in this project")
        if current is not None and current["rev"] != wanted:
            raise MapRefused("stale_rev", "it has changed since that revision", _item(current, self.hidden))

    # ── The checks ──

    def _stamped(self, kind: str, item: dict[str, Any]) -> dict[str, Any]:
        """The item with what only the store says of it, checked as the wire has it."""
        item["observed_at"] = self.at
        if isinstance(item.get("effective_at"), int):
            item["effective_at"] = min(item["effective_at"], self.at)  # a time off another clock, such as GitHub's
        if kind == "source":
            item.pop("rev", None)
            item["latest"] = None  # what it is at now is for each read to ask
            return cast("dict[str, Any]", check_source(item))
        item["rev"] = self.rev + 1
        if kind == "edge":
            edge = check_edge(item)
            if edge["id"] != edge_id(self.project, edge["relation"], edge["from_id"], edge["to_id"]):
                raise MapInvalid("edge.id", "is of its project, its relation and its ends")
            return cast("dict[str, Any]", edge)
        if item.get("kind") != kind:
            raise MapInvalid("record.kind", "is the kind of the event")
        return cast("dict[str, Any]", check_record(item))

    def _check_actor(self, kind: str, item: Mapping[str, Any], producer: str) -> None:
        """The bridge says who did what it read. Anyone else speaks for themselves alone."""
        if producer == _BRIDGE:
            if kind == "idea":
                raise MapInvalid("record.actor", "is the operator or a session, for the bridge has no ideas")
            return
        if kind == "source":
            raise MapInvalid("source", "is what the bridge read, and nobody else's to say")
        if _producer(item["actor"]) != producer:
            raise MapInvalid(f"{'edge' if kind == 'edge' else 'record'}.actor", "is who says it")
        if kind == "result" and item["proof"]["kind"] != "claim":
            raise MapInvalid("record.proof", "is a claim, but for what the bridge read")
        if kind == "result" and (item.get("card") or {}).get("standing") == "settled":
            raise MapInvalid("record.card.standing", "is provisional, until the bridge saw the work end")

    def _check_beside(self, kind: str, item: Mapping[str, Any]) -> None:
        """What the item may not say beside what is there (module note)."""
        named = _cited(item) | {item[end] for end in ("from_id", "to_id") if end in item}
        held = self.conn.execute(
            f"SELECT COUNT(*) FROM map_index WHERE project = ? AND until IS NULL AND subject IN {_LISTED}",
            (self.project, compact_json(sorted(named))),
        ).fetchone()[0]
        if held != len(named):
            raise MapRefused("unknown_ref", "it names something that is not in this project")
        if kind == "edge":
            if item["standing"] != "suggested":
                self._check_join(item)
        elif kind != "source" and not can_settle(cast(Record, item)):
            settles = self.conn.execute(
                "SELECT 1 FROM map_index WHERE project = ? AND from_id = ? AND until IS NULL AND known = 1 AND relation = 'settles'",
                (self.project, item["id"]),
            ).fetchone()
            if settles is not None:
                raise MapInvalid("record", "closes a branch, so it keeps its proof or its answer, its scope and its reason")

    def _check_join(self, edge: Mapping[str, Any]) -> None:
        if edge["relation"] == "settles":
            start = self._current(edge["from_id"])
            if start is None or not can_settle(cast(Record, _item(start, self.hidden))):
                raise MapInvalid("edge.from_id", "closes a branch with proof or an answer, a scope and a reason")
        if edge["relation"] in MAP_ACYCLIC_RELATIONS and self._leads_to(edge["to_id"], edge["from_id"], edge["relation"]):
            raise MapInvalid("edge.to_id", f"makes a {edge['relation']} that goes round")

    def _leads_to(self, start: str, end: str, relation: str) -> bool:
        found = self.conn.execute(
            "WITH RECURSIVE after(ref) AS (SELECT ? UNION SELECT i.to_id FROM after CROSS JOIN map_index i"
            " ON i.project = ? AND i.from_id = after.ref AND i.until IS NULL AND i.known = 1 AND i.relation = ?)"
            " SELECT 1 FROM after WHERE ref = ?",
            (start, self.project, relation, end),
        ).fetchone()
        return found is not None

    # ── The write ──

    def _keep(
        self, event: MapEvent, producer: str, asked: str | None, digest: str, item: dict[str, Any], current: sqlite3.Row | None
    ) -> Kept:
        self._check_actor(event.kind, item, producer)
        self._check_beside(event.kind, item)
        body = {name: value for name, value in item.items() if name != "rev" or event.kind == "source"}
        quotes = {name: body[name] for name in _quoted(event.kind, producer, body, current) if body.get(name) is not None}
        if current is not None and current["rev"] in self.hidden:
            quotes = {**{name: value for name, value in _quotes(current, ()).items() if body.get(name) is None}, **quotes}
        body.update(dict.fromkeys(quotes))
        text, quoted = compact_json(body), compact_json(quotes) if quotes else None
        self.insert(event.kind, item["id"], producer, event.press, asked, digest, text, quoted)
        _index(self.conn, self.project, self.rev, item["id"], event.kind, body)
        return Kept(cast(Item, item), self.rev, replayed=False)

    def insert(
        self,
        kind: str,
        subject: str,
        producer: str,
        press: str | None,
        asked: str | None,
        digest: str,
        text: str,
        quoted: str | None,
    ) -> None:
        size, quoted_size = utf8_bytes(text), utf8_bytes(quoted) if quoted is not None else 0
        self._make_room(producer, size + quoted_size)
        rev = self.rev + 1
        self.conn.execute(
            "INSERT INTO map_events (project, rev, subject, kind, observed_at, producer, press, asked, said, bytes, body)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (self.project, rev, subject, kind, self.at, producer, press, asked, digest, size, text),
        )
        if quoted is not None:
            self.conn.execute(
                "INSERT INTO map_quotes (project, rev, bytes, quotes) VALUES (?, ?, ?, ?)",
                (self.project, rev, quoted_size, quoted),
            )
        self.rev = rev

    def _make_room(self, producer: str, size: int) -> None:
        """Count one more event of `size` bytes, or refuse it."""
        kept_free = 0 if producer == _OPERATOR else 1
        if self.rev + 1 > MAP_EVENTS_MAX - kept_free * MAP_OPERATOR_EVENTS:
            raise MapRefused("full", "this project has all the events it may have")
        self.bytes += size
        self.all_bytes += size
        if self.bytes > MAP_PROJECT_MAX_BYTES - kept_free * MAP_OPERATOR_BYTES:
            raise MapRefused("full", "this project has all the bytes it may have")
        if self.all_bytes > MAP_STORE_MAX_BYTES - kept_free * MAP_OPERATOR_BYTES:
            raise MapRefused("full", "the map has all the bytes it may have")
        if producer in (_OPERATOR, _BRIDGE):
            return
        if producer not in self.sent:
            self.sent[producer] = self.conn.execute(
                "SELECT COUNT(*) FROM map_events WHERE project = ? AND producer = ?", (self.project, producer)
            ).fetchone()[0]
        self.sent[producer] += 1
        if self.sent[producer] > MAP_SESSION_EVENTS_MAX:
            raise MapRefused("full", f"a session adds at most {MAP_SESSION_EVENTS_MAX} events to a project")

    def _sum(self, among: str, *args: str) -> int:
        tables: Iterable[str] = ("map_events", "map_quotes")
        return sum(
            self.conn.execute(f"SELECT COALESCE(SUM(bytes), 0) FROM {table}{among}", args).fetchone()[0] for table in tables
        )


def what_was_read(item: Item) -> MapEvent:
    """An item off a source, such as one of `links.to_store`, as the event with which the bridge says it."""
    kind = "source" if "locator" in item else "edge" if "relation" in item else item["kind"]
    return MapEvent(kind, item, {"kind": _BRIDGE})


def _quoted(kind: str, producer: str, body: Mapping[str, Any], current: sqlite3.Row | None) -> tuple[str, ...]:
    """The fields of an event that only quote (QUOTED, DRAFTED)."""
    if kind != "idea":
        return (*QUOTED.get(kind, ()), *(("scope",) if body.get("card") is not None else ()))
    if producer != _OPERATOR:
        return DRAFTED
    before = json.loads(current["quotes"]) if current is not None and current["quotes"] is not None else {}
    handed_on = (name for name in DRAFTED if name in before and before[name] == body[name])
    return tuple(name for name in handed_on if name != "scope" or body["state"] != "settled")


def _may_change(producer: str, before: str) -> bool:
    """Whether one may say anew what `before` said: the operator always, the bridge all but the operator's, a session its own."""
    return producer in (_OPERATOR, before) or (producer == _BRIDGE and before != _OPERATOR)


def _producer(actor: Mapping[str, str]) -> str:
    """Who says it, as a row has it: a session by its lineage, which outlives its name."""
    kind = actor["kind"]
    return f"session:{actor['lineage']}" if kind == "session" else kind
