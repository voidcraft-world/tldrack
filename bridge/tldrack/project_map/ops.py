"""What an op of the map is: who may ask it, how its request and its reply are checked, and what answers it.

A module of the map has a table of these, `OPS`, by the name that a request's `op` has. `routes.py` lists the modules and asks
everything that is the same for each op, so a handler starts with a request that parsed, a caller that may ask it and, when the op is
of a project, that project open. `wire_ops` makes the table of ops that `wire.py` has. A module with a wire of its own brings its own
`parse` and `check`.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from tldrack.findings import FindingStore
from tldrack.lead.runs import LeadRuns
from tldrack.lessons.own_words import repeats_a_lesson
from tldrack.lessons.store import LessonStore
from tldrack.plans import PlanStore
from tldrack.project_map import wire
from tldrack.project_map.access import Caller
from tldrack.project_map.run_index import RunIndex
from tldrack.project_map.run_sources import RunRead, run_records
from tldrack.project_map.store import MapProject, MapRefused, MapStore
from tldrack.review_store import ReviewStore

if TYPE_CHECKING:
    from tldrack.project_map.history_sources import HistoryOwners
    from tldrack.project_map.playbook_handoff import Handoffs

#: Neither says that there is a lesson that the reader does not know of, and neither names one.
REPEATS = "this repeats a lesson that your step was given: write what you found in your own words, and leave its id out"
UNCHECKED = "what this says could not be checked right now, so nothing was kept: trying again is fine"
#: The fields of a card and of an idea in the order that a reader comes to them (`ResultCard.vue`, `near.py`). Any other comes after.
_READING_ORDER = (
    *("title", "outcome", "how", "weakest", "next", "decision", "changes", "unless"),
    *("detail", "test", "owner", "revisit", "scope", "paths", "conditions", "revision", "pr"),
)
OFF = "the project map is off: the operator switches on Project map on the rack's Settings page"


@dataclass(frozen=True)
class TriedStores:
    """What only the operator is shown beside a tree: who may see what of it is owned by `visibility.py`, see the note there. `on` says
    whether the part of the rack that a kind of it is of (`tried_wire.MAP_TRIED_KINDS`) is switched on."""

    findings: FindingStore
    reviews: ReviewStore
    lessons: LessonStore
    on: Callable[[str], bool]


@dataclass(frozen=True)
class MapRack:
    """What the map reads and keeps. `on` is the switch. `ledger` is where the session ledger is, or None when there is none. `tried` is
    read by the op `tried` and by the project's history. `owners` is asked at each read of that history, for a plugin comes and goes, and
    None leaves out every owner that is not here. `reading` lets one run be read and kept at a time: of two reads at once, the older one
    would be kept last."""

    store: MapStore
    runs: LeadRuns
    plans: PlanStore
    on: Callable[[], bool]
    ledger: Callable[[], Path | None] = lambda: None
    tried: TriedStores | None = None
    owners: Callable[[], HistoryOwners] | None = None
    handoffs: Handoffs | None = None
    reading: threading.Lock = field(default_factory=threading.Lock)

    @property
    def index(self) -> RunIndex:
        return RunIndex(self.store, self.runs)

    def run_to_store(self, project: str, repo: str, run_id: str) -> RunRead | None:
        """`run_records` of one run of a project, as the store takes it: it knows by the source's own words that nothing is new."""
        return run_records(self.runs, self.plans, project=project, repo=repo, run_id=run_id, clock=self.store.clock)

    def read_run(self, project: str, repo: str, run_id: str) -> RunRead | None:
        """The same to answer with, without what was erased from the map: the rack's own rows still have it (`erased.py`)."""
        read = self.run_to_store(project, repo, run_id)
        cover = self.store.cover_of(project)
        if read is None or not cover.erasures:
            return read
        return replace(
            read,
            sources={ref: cover.item(source, (ref,)) for ref, source in read.sources.items()},
            records=[cover.item(record, (record["id"], *record["evidence"])) for record in read.records],
        )

    def check_on(self) -> None:
        if not self.on():
            raise MapRefused("off", OFF)


def check_own_words(rack: MapRack, actor: Mapping[str, str], said: Mapping[str, Any]) -> None:
    """Refuse what a session wants kept when it repeats a lesson of its own step: owned by `lessons/own_words.py`, see the note there.
    It comes before anything is read or kept for the write. The operator's own writes are not asked about."""
    if repeats_a_lesson(rack.runs.db.read, actor["name"], actor["lineage"], _texts(said)):
        raise MapRefused("invalid", REPEATS)


def _texts(said: object) -> Iterator[str]:
    """Every text in a request, as it is read and not as it was sent."""
    if isinstance(said, str):
        yield said
    elif isinstance(said, list):
        for each in said:
            yield from _texts(each)
    elif isinstance(said, Mapping):
        last = len(_READING_ORDER)
        for name in sorted(said, key=lambda name: _READING_ORDER.index(name) if name in _READING_ORDER else last):
            yield from _texts(said[name])


@dataclass(frozen=True)
class MapCall:
    """One request on its way. `opened` is the project of an op that is of one."""

    rack: MapRack
    caller: Caller
    opened: MapProject | None = None

    @property
    def project(self) -> MapProject:
        if self.opened is None:
            raise TypeError("this op is of no project")
        return self.opened

    def check_on(self) -> None:
        """Asked again before each source is opened, so that a switch that was turned off meanwhile stops a read half way."""
        self.rack.check_on()
        if self.opened is not None:
            self.rack.store.switched_on(self.opened.id)


@dataclass(frozen=True)
class Op:
    """`who`: `reader`, `operator` or `session` (MAP_OPS). `parse` and `check` raise `MapInvalid`. `scoped`: the request has a
    `project`, and it has to be open. A change of a project's settings is not, because it is what opens one."""

    who: str
    parse: Callable[[object], Mapping[str, Any]]
    answer: Callable[[MapCall, Any], object]
    check: Callable[[object], object]
    scoped: bool = True


def for_no_session(answer: Callable[[MapCall, Any], object], why: str) -> Callable[[MapCall, Any], object]:
    """`answer`, refused with `why` to a request that names a pane. That is a session's, whatever else it carries: owned by
    `visibility.py`, see the note there."""

    def answered(call: MapCall, asked: Any) -> object:
        if call.caller.pane:
            raise MapRefused("not_operator", why)
        return answer(call, asked)

    return answered


def wire_ops(answers: Mapping[str, Callable[[MapCall, Any], object]], *, scoped: bool = True) -> Mapping[str, Op]:
    """The table of a module whose ops are the wire's (MAP_OPS): who asks each, and both its checks, are what `wire.py` says."""
    return MappingProxyType(
        {
            name: Op(wire.MAP_OPS[name], wire.check_request, answer, partial(wire.check_reply, name), scoped)
            for name, answer in answers.items()
        }
    )
