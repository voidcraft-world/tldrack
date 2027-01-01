"""Who may be shown what a branch was tried against, and how what they may not see is left out of everything made of it.

TWO AUDIENCES. **A worker** is every session, a LEAD included, and a page that does not prove that it is the operator's. It has the kinds
of source that the map is made of (`wire.MAP_SOURCE_KINDS`). **The operator** has those, and the findings, the reviews and the lessons
of a run as well (`tried_wire.MAP_TRIED_KINDS`), each while its own part of the rack is switched on. A lesson is a trial of its own: a
session that learns of one, or that there is one, is no longer a fair half of the comparison (lessons/assign.py).

A WORKER'S REPLY IS THE SAME, BYTE FOR BYTE, WITH AND WITHOUT WHAT IT MAY NOT SEE. Four things hold that:

- **None of it is in the project's store.** Whatever is stored there moves the project's `rev`, which every reply says. So the operator's
  evidence is read when it is asked for (`review_sources.py`), has no id that the map takes, and is kept nowhere.
- **It has an op of its own**, the operator's. No reply of any other op has a field for it, empty or not.
- **A session that works for a lesson keeps nothing on the map** (`access.py` `Caller.actor`): what it found is that lesson.
- **`audience_projection` comes first**, before anything is counted, ranked, cut or cached. A total or an order that is made before it
  says that something was there.

WHERE A THING COMES FROM GOES WITH IT. A `Traced` thing has the kinds it was read from itself, and the ids of what it was reached
through or made of. It is shown when all of its own kinds are the reader's and everything that it names is shown. So a goal that rests on
a lesson goes with it, and so does what rests on that goal. What names a thing that nobody traced, or says nothing of where it is
from, is left out: nobody can tell what it would give away.

One thing can be reached in two ways, and is there twice then. One way that is open is enough.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from tldrack.project_map.access import Caller
from tldrack.project_map.tried_wire import MAP_TRIED_KINDS
from tldrack.project_map.wire import MAP_NODE_KINDS, MAP_SOURCE_KINDS


@dataclass(frozen=True)
class Audience:
    """Who reads (module note), and the kinds of source that are theirs now."""

    operator: bool
    kinds: frozenset[str]


WORKER = Audience(operator=False, kinds=frozenset(MAP_SOURCE_KINDS))


def audience_of(caller: Caller, on: Callable[[str], bool]) -> Audience:
    """`on` says whether the part of the rack that a kind of MAP_TRIED_KINDS is of is switched on. It is not asked for a worker. A
    request that names a pane is a session's, whatever else it carries."""
    if caller.not_operator is not None or caller.pane:
        return WORKER
    return Audience(operator=True, kinds=WORKER.kinds | {kind for kind in MAP_TRIED_KINDS if on(kind)})


@dataclass(frozen=True)
class Traced:
    """A thing with where it comes from (module note). `names` are ids of other things that are traced beside it."""

    id: str
    origins: frozenset[str]
    names: frozenset[str] = frozenset()
    item: Any = None


#: Of what the map itself holds: its kinds of source, and a record that cites nothing, which is its own origin.
PROJECT = Audience(operator=True, kinds=WORKER.kinds | frozenset(MAP_NODE_KINDS))


def traced(item: Mapping[str, Any], kind: str, carried: Any = None) -> Traced:
    """A source, a record or a link of the map with where it comes from. `carried` goes with it, or the item itself."""
    locator = item.get("locator")
    names = frozenset([*(item[key] for key in ("from_id", "to_id", "origin") if item.get(key)), *item.get("evidence", [])])
    origins = frozenset([locator["kind"]]) if locator else frozenset() if names else frozenset([kind])
    return Traced(item["id"], origins, names, item if carried is None else carried)


def audience_projection(traced: Iterable[Traced], audience: Audience) -> list[Traced]:
    """What of `traced` this audience may see, in the order it came. The same as if the rest had never been there."""
    left = [each for each in traced if (each.origins or each.names) and each.origins <= audience.kinds]
    while True:
        shown = {each.id for each in left}
        kept = [each for each in left if each.names <= shown]
        if len(kept) == len(left):
            return kept
        left = kept


def history_audience(caller: Caller, on: Callable[[str], bool]) -> Audience:
    """History imports can include a lesson's fix, a procedure taught by it or words from its session. Only the
    operator gets the additional owners, even when there is no lesson id on a row. A fix also needs its subject."""
    audience = audience_of(caller, on)
    if not audience.operator:
        return audience
    extra = {kind for kind in ("pr", "plan", "ledger", "playbook", "coordinator") if on(kind)}
    return Audience(True, audience.kinds | extra)
