"""What an op of the map is: who may ask it, how its request and its reply are checked, and what answers it.

A module of the map has a table of these, `OPS`, by the name that a request's `op` has. `routes.py` lists the modules and asks
everything that is the same for each op, so a handler starts with a request that parsed, a caller that may ask it and, when the op is
of a project, that project open. A module with a wire of its own brings its own `parse` and `check`.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from tldrack.lead.runs import LeadRuns
from tldrack.plans import PlanStore
from tldrack.project_map.access import Caller
from tldrack.project_map.run_index import RunIndex
from tldrack.project_map.store import MapProject, MapRefused, MapStore

OFF = "the project map is off: the operator switches on Project map on the rack's Settings page"


@dataclass(frozen=True)
class MapRack:
    """What the map reads and keeps. `on` is the switch. `reading` lets one run be read and kept at a time: of two reads at once,
    the older one would be kept last."""

    store: MapStore
    runs: LeadRuns
    plans: PlanStore
    on: Callable[[], bool]
    reading: threading.Lock = field(default_factory=threading.Lock)

    @property
    def index(self) -> RunIndex:
        return RunIndex(self.store, self.runs)

    def check_on(self) -> None:
        if not self.on():
            raise MapRefused("off", OFF)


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
