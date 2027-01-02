"""Who may ask the map what, and what of a project one selection shows.

WHO ASKS IS PROVED BY THE BRIDGE and is never in a request. `main.py` § Project map reads it off the headers into a `Caller`:

- **the operator**: the decision secret, from the rack's own page. What changes a project, and what lists those that are off, is theirs.
  A page names no pane, so a request that does is a session's, whatever secret it carries.
- **a session**: its pane. It reads the one project whose repository it works in. Any other is `unknown_project` for it, enrolled or
  not, so that it learns of none. A pane that names no live session is refused, never read as no pane.
- **the page**: an origin that the bridge serves. It reads every project that is on, one at a time.

A SESSION THAT WORKS FOR A LESSON KEEPS NOTHING HERE. One that reads a run for a lesson, or that turns one into code, has the lesson in
front of it, and a card or an idea of it would show that to every worker and LEAD. The bridge stamps such a session when it starts it
(`session_lineage.py`). It may read like any other. Why no worker may learn of a lesson: owned by `visibility.py`, see the note there.

Anyone else, a shell that names no pane for one, reads nothing. Like the decision secret this is friction and no wall: a process of
this user can forge a header (decision_secret.py).

ONE SELECTION SHOWS ONE RUN, WITH WHAT IS JOINED TO IT. `visible_records` starts at the thing that is selected and climbs to the run it
is of. Everything of that run is shown, then the records that cite any of it, then the records that those are linked to, however far.
Another run is not opened up for a link that leads into it: its record is there, and the rest of it is a selection of its own.

THE FILTER COMES FIRST. Every id is asked of a `MapView`, which is of one project at one revision, so what another project has and what
came later is never fetched, never followed and never counted. What a page names and leaves out is `elsewhere`.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from typing import Any, cast

from tldrack.project_map.store import MapProject, MapRefused, MapStore, MapView
from tldrack.project_map.wire import MAP_REPLY_MAX, Absent, Edge, Record, SourceRef, node_kind, source_id

NO_READER = "the map is read from the rack's own page or from a session's pane (X-VC-Pane)"
NO_SESSION = "X-VC-Pane names no live session on this rack"
A_SESSION = "only the operator asks for this, and a request that names a pane is a session's"
NO_LINEAGE = "this is for a rack session with a lineage, from its own pane (X-VC-Pane)"
FOR_A_LESSON = "this session works for a lesson, and what comes of that is on the LESSONS page, never on the map"
NOT_ENROLLED = "no such project is enrolled"
NO_REF = "this project has no such source or record"


@dataclass(frozen=True)
class Caller:
    """Who sent a request (module note). `not_operator` is why it is not the operator's, or None. `pane`: it names one. `session` is
    the live session of that pane, and `directory` where that works. `for_lesson`: it was started to work on a lesson."""

    not_operator: str | None
    page: bool = False
    pane: bool = False
    session: str | None = None
    lineage: str | None = None
    directory: str | None = None
    for_lesson: bool = False

    def actor(self) -> dict[str, str]:
        """The session as the wire names it, for whatever it wants kept. Refused for one whose words may not be (module note)."""
        if self.session is None or self.lineage is None:
            raise MapRefused("no_session", NO_LINEAGE)
        if self.for_lesson:
            raise MapRefused("no_session", FOR_A_LESSON)
        return {"kind": "session", "lineage": self.lineage, "name": self.session}


def check_caller(who: str, caller: Caller) -> None:
    """Refuse a caller that is not `who` (MAP_OPS): `operator`, `session` or `reader`."""
    if who == "operator":
        if caller.not_operator is not None:
            raise MapRefused("not_operator", caller.not_operator)
        if caller.pane:
            raise MapRefused("not_operator", A_SESSION)
    elif who == "session":
        caller.actor()
    elif caller.pane:
        if caller.session is None:
            raise MapRefused("no_session", NO_SESSION)
    elif not caller.page:
        raise MapRefused("no_session", NO_READER)


def own_project(store: MapStore, caller: Caller) -> MapProject | None:
    """The project of the repository that the calling session works in."""
    return store.project_at(caller.directory) if caller.directory else None


def open_project(store: MapStore, caller: Caller, who: str, project: str) -> MapProject:
    """The project that this caller asks about, once it may be read by it now."""
    if who != "operator" and caller.pane:
        own = own_project(store, caller)
        if own is None or own.id != project:
            raise MapRefused("unknown_project", NOT_ENROLLED)
    return store.opened(project)


@dataclass(frozen=True)
class Visible:
    """One page of what a selection shows. `cut`: there is more to it than a reply can hold."""

    records: list[Record]
    next_before: int | None
    sources: list[SourceRef]
    edges: list[Edge]
    absent: list[Absent]
    cut: bool


def visible_records(view: MapView, ref: str | None, *, limit: int, before: int | None, known_only: bool = False) -> Visible:
    """One page of the records that `ref` shows, or of all of them, with every source and link that belongs to it."""
    near = _Near(view, known_only)
    if ref is None:
        records, next_before = view.records(limit=limit, before=before)
        near.add(record["id"] for record in records)
        near.add(cited for record in records for cited in _cites(record) if node_kind(cited) == "source")
    else:
        near.around(ref)
        held = view.items([each for each in near.ids if node_kind(each) != "source"])
        found = sorted((cast(Record, item) for item in held.values()), key=lambda record: -record["rev"])
        left = [record for record in found if before is None or record["rev"] < before]
        records = left[:limit]
        next_before = records[-1]["rev"] if len(left) > limit else None
    sources = [cast(SourceRef, item) for item in view.items([each for each in near.ids if node_kind(each) == "source"]).values()]
    page = {item["id"] for item in (*records, *sources)}
    absent = dict.fromkeys(each for record in records for each in _cites(record) if each not in page)
    if ref is not None and ref not in page:
        absent[ref] = None
    if len(absent) > MAP_REPLY_MAX:  # MAP_PAGE_MAX records that cite MAP_EVIDENCE_MAX things each
        raise MapRefused("full", "this page names more than a reply can hold: ask for fewer records")
    edges = []
    for edge in near.edges(near.ids):
        ends = {edge["from_id"], edge["to_id"]}
        # A link between two sources is of the page when both are there. One of a record is, when the record is.
        if not (ends <= page or any(node_kind(end) != "source" and end in page for end in ends)):
            continue
        new = [each for each in (*sorted(ends), *edge["evidence"]) if each not in page and each not in absent]
        if len(absent) + len(new) > MAP_REPLY_MAX:
            near.cut = True
            continue
        absent.update(dict.fromkeys(new))
        edges.append(edge)
    return Visible(
        records=records,
        next_before=next_before,
        sources=sources,
        edges=edges,
        absent=[Absent(id=each, state="elsewhere", reason=None) for each in absent],
        cut=near.cut,
    )


def _cites(record: Record) -> list[str]:
    origin = cast("dict[str, Any]", record).get("origin")
    return [*record["evidence"], *([origin] if origin is not None else [])]


class _Near:
    """The ids that a selection shows, in the order they were found, and never more than a reply can hold."""

    def __init__(self, view: MapView, known_only: bool) -> None:
        self.known_only = known_only
        self.view = view
        self.ids: dict[str, None] = {}
        self.cut = False

    def add(self, refs: Iterable[str]) -> list[str]:
        """Take what is new of `refs`, as far as there is room. What was taken."""
        new = [ref for ref in dict.fromkeys(refs) if ref not in self.ids]
        room = MAP_REPLY_MAX - len(self.ids)
        self.cut = self.cut or len(new) > room
        self.ids.update(dict.fromkeys(new[:room]))
        return new[:room]

    def edges(self, refs: Collection[str]) -> list[Edge]:
        found, more = self.view.edges(refs, known_only=self.known_only) if refs else ([], False)
        self.cut = self.cut or more
        return found

    def around(self, ref: str) -> None:
        if ref not in self.view.items([ref]):
            raise MapRefused("unknown_ref", NO_REF)
        if node_kind(ref) == "source":
            self.add([ref])
        else:
            self._take([ref])  # with all that it rests on, for an idea may rest on a record and only that on a run
        self._below(self._runs())
        self._citing([each for each in self.ids if node_kind(each) == "source"])
        self._linked([each for each in self.ids if node_kind(each) != "source"])

    def _runs(self) -> list[str]:
        """The runs that what was found is of: named by a source, or what a decision is part of."""
        sources = [each for each in self.ids if node_kind(each) == "source"]
        held = {each: cast(SourceRef, item)["locator"] for each, item in self.view.items(sources).items()}
        questions = {each for each, locator in held.items() if locator["kind"] == "decision"}
        wholes = [
            edge["to_id"] for edge in self.edges(questions) if edge["relation"] == "part_of" and edge["from_id"] in questions
        ]
        located = [*held.values(), *(cast(SourceRef, item)["locator"] for item in self.view.items(wholes).values())]
        named = dict.fromkeys(locator["run"] for locator in located if "run" in locator)
        runs = [source_id(self.view.project["id"], {"kind": "run", "run": run}) for run in named]
        self.add(runs)
        return [run for run in runs if run in self.ids]

    def _below(self, wholes: list[str]) -> None:
        """What is part of a run, what is part of its steps, and the plan's steps that those were for."""
        parts = self._ends(wholes, "part_of")
        self._ends(parts, "part_of")
        delivered = [edge["to_id"] for edge in self.edges(parts) if edge["relation"] == "delivers" and edge["from_id"] in parts]
        self.add(delivered)

    def _ends(self, wholes: Collection[str], relation: str) -> list[str]:
        """What the links of this relation that end at one of `wholes` start at."""
        starts = [edge["from_id"] for edge in self.edges(wholes) if edge["relation"] == relation and edge["to_id"] in wholes]
        self.add(starts)
        return [each for each in dict.fromkeys(starts) if each in self.ids]

    def _citing(self, refs: Collection[str]) -> list[str]:
        """The records that rest on one of `refs`, with the sources that they cite beside it."""
        found, more = self.view.cited_by(refs) if refs else ([], False)
        self.cut = self.cut or more
        return self._take(found)

    def _linked(self, records: list[str]) -> None:
        """The records that these are linked to, or that rest on them, until there are no more."""
        while records:
            ends = [end for edge in self.edges(records) for end in (edge["from_id"], edge["to_id"]) if node_kind(end) != "source"]
            records = [*self._take(ends), *self._citing(records)]

    def _take(self, records: Iterable[str]) -> list[str]:
        taken: list[str] = []
        waiting = list(records)
        while waiting:
            new = self.add(waiting)
            taken.extend(new)
            cited = [ref for item in self.view.items(new).values() for ref in _cites(cast(Record, item))]
            # A record that is cited is followed as one that is linked. A source is shown, and leads no further.
            self.add(ref for ref in cited if node_kind(ref) == "source")
            waiting = [ref for ref in cited if node_kind(ref) != "source"]
        return taken
