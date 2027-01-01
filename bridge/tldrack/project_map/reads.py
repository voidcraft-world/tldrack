"""What a reader sees of one project: its runs, what a selection shows, one source, the history of a record, and a search.

A RUN IS READ WHEN SOMEBODY OPENS IT OR ASKS WHAT CHANGED: no timer, no poll and no end of a run leads here. The first page of a
`select` or `tree`, and a `source`, read the run that the selected thing is of, as it is now, and put what is new in the project's store.
A run that was read before and has not changed adds nothing. Which files a merge changed is asked of git then too, until the
store has it (`merge_scope.py`). A further page, a view of the past, a history and a search read what the store holds. So does everything
about a thing that no run holds. An idea is of no run, but where it was found is: that one is read, so that an idea whose proof is gone
says so.

WHAT WAS LOOKED AT is said for each page. A selection of a run has that run's coverage. One of the whole project cannot say that all
of it was read, so nothing in it is `covered`: it is `partial`, for older runs may be unread. A page that a reply cannot hold in full
is `partial` too, and so is a run that the store had no room for: what was there before is shown.

WHAT A SOURCE IS AT NOW (`latest`) is known of the run that was just read, and of nothing else. The words of a source come from the
part of the rack that owns it, are cleaned as every other text of the map is, and are stored nowhere. A merge has none: its commit and
its pull request are in its result. The switch is asked again before each source is opened (`MapCall.check_on`).

A SEARCH LOOKS THROUGH THE RECORDS, page by page, and says how far it came and how many runs it could not see into.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from tldrack.lessons.evidence import kept_bytes
from tldrack.project_map import wire
from tldrack.project_map.access import NO_REF, Visible, visible_records
from tldrack.project_map.links import Links, areas, exact_links, to_store
from tldrack.project_map.merge_scope import with_merge_scopes
from tldrack.project_map.ops import MapCall, wire_ops
from tldrack.project_map.run_index import IndexedRun
from tldrack.project_map.run_sources import (
    COVERED,
    NONE_RECORDED,
    NOT_CHECKED,
    REMOVED,
    UNREADABLE,
    RunRead,
    area_of,
    cleaned,
    run_records,
)
from tldrack.project_map.store import MapRefused, MapView, in_batches, what_was_read

OLDER_UNREAD = wire.Coverage(state="partial", reason="older_unread")
LIMITED = wire.Coverage(state="partial", reason="limit")


@dataclass(frozen=True)
class Opened:
    """A run that was just read. `full`: the store had no room for what is new of it, and how it said so."""

    read: RunRead
    links: Links
    full: MapRefused | None


def open_run(call: MapCall, ref: str) -> Opened | None:
    """Read the run that `ref` is of and keep it, or None when no run of the project has it. Of an idea: the run it was found in."""
    rack, project = call.rack, call.project.id
    found = ref
    if wire.node_kind(ref) == "idea":
        idea = rack.store.read_as_of(project).items([ref]).get(ref)
        origin = cast(wire.Idea, idea)["origin"] if idea is not None else None
        if origin is None:
            return None
        found = origin
    run = rack.index.run_of(project, found)
    if run is None:
        return None
    with rack.reading:
        return read_indexed(call, run)


def read_indexed(call: MapCall, run: IndexedRun) -> Opened | None:
    """Open one run already located in this project's index. Caller holds rack.reading."""
    rack, project = call.rack, call.project.id
    call.check_on()
    read = run_records(rack.runs, rack.plans, project=project, repo=run.repo, run_id=run.id, clock=rack.store.clock)
    if read is None:
        return None
    call.check_on()
    read = with_merge_scopes(read, rack.store, call.project.repository)
    links = exact_links(read)
    call.check_on()
    try:
        for part in in_batches(to_store(read, links)):
            rack.store.append_events(project, [what_was_read(item) for item in part])
    except MapRefused as refused:
        if refused.code != "full":
            raise
        return Opened(read, links, refused)
    return Opened(read, links, None)


def have_refs(call: MapCall, refs: Iterable[str | None]) -> None:
    """Have each thing that a new record names in the project's store. A run that one of them is of is read then, like one that
    somebody opens. What no run of the project has is `unknown_ref`. The switch is asked again after the last read."""
    store, project = call.rack.store, call.project.id
    wanted = [ref for ref in refs if ref is not None]
    held = store.read_as_of(project).items(wanted)
    for ref in wanted:
        if ref in held:
            continue
        opened = open_run(call, ref)
        if ref not in store.read_as_of(project).items([ref]):
            raise opened.full if opened is not None and opened.full is not None else MapRefused("unknown_ref", NO_REF)
    call.check_on()


# ── The runs ──────────────────────────────────────────────────────────────────────────────────────────────────────


def _runs(call: MapCall, asked: wire.RunsRequest) -> wire.RunsReply:
    project, index = call.project, call.rack.index
    listed = index.runs_of(project.id)
    if "before" in asked:
        place = next((place for place, run in enumerate(listed) if run.source == asked["before"]), None)
        if place is None:
            raise MapRefused("unknown_ref", NO_REF)
        listed = listed[place + 1 :]
    page = listed[: asked["limit"]]
    view = call.rack.store.read_as_of(project.id)
    held = view.items([run.source for run in page])
    now = view.read_at
    rows: list[wire.Run] = [
        {
            "source": run.source,
            "run": run.id,
            "title": run.title,
            "started_at": min(run.started_at, now),
            "ended_at": min(run.ended_at, now) if run.ended_at is not None else None,
            "read": run.source in held,
            "record": index.landing(project.id, run),
        }
        for run in page
    ]
    return {"project": project.wire(), "runs": rows, "next_before": page[-1].source if len(listed) > len(page) else None}


# ── A selection ───────────────────────────────────────────────────────────────────────────────────────────────────


def select_page(call: MapCall, asked: wire.SelectRequest) -> wire.SelectReply:
    project, ref, known_at = call.project, asked["ref"], asked["known_at"]
    first = ref is not None and known_at is None and "rev" not in asked
    opened = open_run(call, cast(str, ref)) if first else None
    view = call.rack.store.read_as_of(project.id, known_at=known_at, rev=asked.get("rev"))
    try:
        # Sessions never follow guesses, even before one is dismissed. Looking up corrections here would reveal a dismissal.
        seen = visible_records(view, ref, limit=asked["limit"], before=asked.get("before"), known_only=call.caller.pane)
    except MapRefused as refused:
        if refused.code == "unknown_ref" and opened is not None and opened.full is not None:
            raise opened.full from None  # it is there, and there was no room for it
        raise
    return {
        "project": view.project,
        "selection": {"project": project.id, "ref": ref, "known_at": known_at},
        "rev": view.rev,
        "read_at": view.read_at,
        "records": seen.records,
        "sources": [as_it_is_now(source, opened) for source in seen.sources],
        "edges": seen.edges,
        "absent": seen.absent,
        "coverage": _looked_at(seen, opened, of_a_run=ref is not None),
        "next_before": seen.next_before,
    }


def as_it_is_now(source: wire.SourceRef, opened: Opened | None) -> wire.SourceRef:
    """A stored source with what it is at now, when its run was just read."""
    read = opened.read.sources.get(source["id"]) if opened is not None else None
    if read is None or read["revision"] != source["revision"] or read["coverage"] != source["coverage"]:
        return source
    return cast(wire.SourceRef, {**source, "latest": read["latest"]})


def _looked_at(seen: Visible, opened: Opened | None, *, of_a_run: bool) -> list[wire.Area]:
    """What was looked at for a page, every kind of source once (module note)."""
    by_kind: dict[str, list[wire.Coverage]] = {}
    for source in seen.sources:
        by_kind.setdefault(source["locator"]["kind"], []).append(source["coverage"])
    if opened is not None:
        looked = areas(opened.read, opened.links)
    elif of_a_run and "run" in by_kind:
        looked = [wire.Area(kind=kind, **_stored_area(kind, by_kind.get(kind, []))) for kind in wire.MAP_SOURCE_KINDS]
    else:
        return [wire.Area(kind=kind, **(OLDER_UNREAD if kind in by_kind else NOT_CHECKED)) for kind in wire.MAP_SOURCE_KINDS]
    if not seen.cut and (opened is None or opened.full is None):
        return looked
    return [area if area["state"] == "unavailable" else wire.Area(kind=area["kind"], **LIMITED) for area in looked]


def _stored_area(kind: str, coverages: list[wire.Coverage]) -> wire.Coverage:
    """What the store says was looked at when a run was read. That no plan was linked does not say whether one was there."""
    if coverages:
        return area_of(coverages)
    return NOT_CHECKED if kind in ("plan_step", "turn", "file") else NONE_RECORDED


# ── One source ────────────────────────────────────────────────────────────────────────────────────────────────────


def _source(call: MapCall, asked: wire.SourceRequest) -> wire.SourceReply:
    project = call.project
    opened = open_run(call, asked["source"])
    view = call.rack.store.read_as_of(project.id)
    held = view.items([asked["source"]]).get(asked["source"])
    if held is None:
        raise opened.full if opened is not None and opened.full is not None else MapRefused("unknown_ref", NO_REF)
    source = as_it_is_now(cast(wire.SourceRef, held), opened)
    call.check_on()
    if source["locator"]["kind"] == "plan_step":
        source, text = _plan_words(call, source)
    else:
        source, text = _run_words(source, opened)
    shown = cleaned(text) if source["coverage"]["state"] in ("covered", "partial") else ""
    most = wire.MAP_EXCERPT_MAX
    excerpt: wire.Excerpt | None = {"text": shown[:most], "cut": len(shown) > most} if shown else None
    return {"project": view.project, "source": source, "excerpt": excerpt}


def _run_words(source: wire.SourceRef, opened: Opened | None) -> tuple[wire.SourceRef, str | None]:
    """What a source of a run says, off the rows that were just read. A report's words are its bytes as they are now."""
    if opened is None or opened.read.run is None:
        return source, None
    read, locator = opened.read, source["locator"]
    kind = locator["kind"]
    if kind == "run":
        return source, read.run["report"] if read.run is not None else None
    if kind == "decision":
        asked = next((row for row in read.decisions if row["key"] == locator["decision"]), None)
        return source, "\n\n".join(
            str(part) for part in (asked["detail"], asked["answer"]) if part
        ) if asked is not None else None
    step = next((row for row in read.steps if row["step_id"] == locator.get("step")), None)
    if step is None:
        return source, None
    if kind == "step":
        return source, step["brief"]
    if kind != "report" or source["coverage"] != COVERED:
        return source, None
    data, lost = kept_bytes(Path(step["report_path"]))
    if data is None:  # it went between the two reads
        gone = REMOVED if lost == "missing" else UNREADABLE
        return cast(wire.SourceRef, {**source, "latest": None, "coverage": gone}), None
    latest = f"sha256:{hashlib.sha256(data).hexdigest()}"
    return cast(wire.SourceRef, {**source, "latest": latest}), data.decode("utf-8", "replace")


def _plan_words(call: MapCall, source: wire.SourceRef) -> tuple[wire.SourceRef, str | None]:
    """What the mirror of a plan says of a step now. A step that is gone since, or a plan that is, says so."""
    held = call.rack.plans.get(source["locator"]["plan"])
    if held is None:
        return cast(wire.SourceRef, {**source, "coverage": UNREADABLE}), None
    step = next((row for row in held["plan"]["steps"] if row["id"] == source["locator"]["step"]), None)
    if step is None:
        coverage = REMOVED if source["coverage"] == COVERED else source["coverage"]
        return cast(wire.SourceRef, {**source, "coverage": coverage}), None
    parts = [step.get(name) for name in ("change", "test", "done_when", "notes")]
    return cast(wire.SourceRef, {**source, "coverage": COVERED}), "\n\n".join(part for part in parts if part)


# ── A record's history, and a search ──────────────────────────────────────────────────────────────────────────────


def _history(call: MapCall, asked: wire.HistoryRequest) -> wire.HistoryReply:
    view, record = call.rack.store.read_as_of(call.project.id), asked["record"]
    if record not in view.items([record]):
        raise MapRefused("unknown_ref", NO_REF)
    records, next_before = view.history(record, limit=asked["limit"], before=asked.get("before"))
    return {"project": view.project, "records": records, "next_before": next_before}


def _search(call: MapCall, asked: wire.SearchRequest) -> wire.SearchReply:
    project, known_at = call.project, asked["known_at"]
    view = call.rack.store.read_as_of(project.id, known_at=known_at, rev=asked.get("rev"))
    words = asked["text"].casefold().split()
    found: list[wire.Record] = []
    next_before: int | None = None
    for looked, (record, more) in enumerate(_older(call, view, asked.get("before")), 1):
        said = _said(record)
        if all(word in said for word in words):
            found.append(record)
        if len(found) == asked["limit"] or looked == wire.MAP_SEARCH_LOOK_MAX:
            next_before = record["rev"] if more else None
            break
    return {
        "project": view.project,
        "known_at": known_at,
        "rev": view.rev,
        "read_at": view.read_at,
        "records": found,
        "unread": unread_runs(call, view, call.rack.index.runs_of(project.id)),
        "next_before": next_before,
    }


def _older(call: MapCall, view: MapView, before: int | None) -> Iterator[tuple[wire.Record, bool]]:
    """The records of a view, newest first, each with whether there are more after it."""
    while True:
        call.check_on()
        page, before = view.records(limit=wire.MAP_PAGE_MAX, before=before)
        for place, record in enumerate(page, 1):
            yield record, place < len(page) or before is not None
        if before is None:
            return


def _said(record: wire.Record) -> str:
    """All that a record says in words, as a search compares it."""
    item = cast("dict[str, Any]", record)
    scope = item["scope"] or {"paths": [], "conditions": None}
    card = item.get("card") or {}
    after = card.get("next") or {}
    names = ("title", "detail", "answer", "outcome", "limits", "test", "owner", "reason", "revisit")
    said = (*(item.get(name) for name in names), card.get("how"), *after.values(), scope["conditions"], *scope["paths"])
    return "\n".join(part for part in said if part).casefold()


def unread_runs(call: MapCall, view: MapView, runs: list[IndexedRun]) -> int:
    """How many runs had started by the time that is asked about, and are not in the view."""
    until = view.read_at if view.known_at is None else view.known_at
    sources = [run.source for run in runs if run.started_at <= until]
    return len(sources) - sum(len(view.items(part)) for part in in_batches(sources, wire.MAP_REPLY_MAX))


OPS = wire_ops({"runs": _runs, "select": select_page, "source": _source, "history": _history, "search": _search})
