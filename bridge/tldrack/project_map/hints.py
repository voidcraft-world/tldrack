"""Possible associations for one record. A match is never an edge in the evidence graph.

Only the operator sees this projection. Start with near's visible window and its checks of saved reports. Remove
obsolete heads before counting words. A direct citation proves only that the id was cited. A shared path, even
the very same file, proves no relationship. Search in both directions, but count a pair only once. Neither a
suggestion nor an operator's correction can contribute evidence to another match.

Corrections are an append-only overlay, outside map_events and feature placement. The key is of both ends and
their evidence, independent of direction of inspection, the project's clock, unrelated changes and the index.
A later correction must name the last event, even after undo. No source words are kept in the log.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Iterable, Iterator, Mapping
from typing import TypedDict

from tldrack.findings import compact_json
from tldrack.lead.close import merge_proof
from tldrack.project_map import near, wire
from tldrack.project_map.access import NO_REF
from tldrack.project_map.erased import is_erased
from tldrack.project_map.ops import MapCall
from tldrack.project_map.run_sources import shown_line
from tldrack.project_map.store import MAP_EVENTS_MAX, MapRefused, switched_on_in, writing

MAP_LINK_ACTIONS = ("confirm", "reject", "hide", "undo")
MAP_LINK_STATES = ("exact", "suggested", "confirmed", "rejected", "hidden")
MAP_LINK_TERMS_MAX = 3


class Link(TypedDict):
    link: str
    from_id: str
    to_id: str
    title: str
    standing: str
    basis: str
    terms: list[str]
    why: str
    sources: list[str]
    event: int


class Correction(TypedDict):
    op: str
    project: str
    record: str
    link: str
    action: str
    if_event: int
    press: str


def _digest(value: object) -> str:
    return hashlib.sha256(compact_json(value).encode()).hexdigest()


def _load(call: MapCall) -> near.Loaded:
    plans: dict[str, dict[str, str]] = {}
    heads: dict[str, dict[str, str]] = {}
    cover = call.rack.store.cover_of(call.project.id)

    def current(item: near.Row) -> bool:
        if "assignment" in item or item.get("latest") not in (None, item.get("revision")):
            return False
        loc = item.get("locator", {})
        if loc.get("kind") == "plan_step":
            key = loc["plan"]
            if key not in plans:
                call.check_on()
                mirror = call.rack.plans.get(key)
                steps = mirror["plan"]["steps"] if mirror else []
                plans[key] = {step["id"]: shown_line(step["title"], f"Plan step {step['id']}") for step in steps}
            title = plans[key].get(loc["step"])
            # A plain first sentence is erased from the title and not from what the plan says later (erased.py).
            return title is not None and (is_erased(item["title"]) or cover.text(title, (item["id"],)) == item["title"])
        if loc.get("kind") != "merge":
            return True
        run = loc["run"]
        if run not in heads:
            call.check_on()
            heads[run] = {row["step_id"]: proof["head"] for row in call.rack.runs.steps(run) if (proof := merge_proof(row))}
        return loc["step"] in heads[run] and heads[run][loc["step"]] == item["revision"]

    return near.load_near(call, include=current)


def _sources(items: Mapping[str, near.Row], *refs: str) -> list[str]:
    """Follow only citations, once per id, never guesses. Leave out a pair whose provenance would be truncated."""
    seen: set[str] = set()
    sources = []
    waiting = list(refs)
    for ref in waiting:
        if ref in seen:
            continue
        seen.add(ref)
        item = items[ref]
        if "locator" in item:
            sources.append(ref)
            if len(sources) > wire.MAP_EVIDENCE_MAX:
                return []
        else:
            waiting.extend(near._cites(item))
    return sorted(sources)


def _paths(item: near.Row) -> list[str]:
    return (item.get("scope") or {}).get("paths", [])


def _match(first: near.Row, second: near.Row, common: set[str]) -> tuple[str, str] | None:
    matches = []
    for left, right in ((first, second), (second, first)):
        for path in _paths(left):
            if found := near.path_match(path, set(), right):
                matches.append((found.rank, found.depth, path if found.rank == 4 else found.why.removeprefix("hint, ")))
    if matches:
        rank, _, why = max(matches)
        return "shared_path", ("same path " if rank == 4 else "") + why
    # Identical headings and copied agent prose are not a second observation.
    if len(common) < 2 or first["title"].casefold() == second["title"].casefold():
        return None
    if first["actor"].get("lineage") and first["actor"].get("lineage") == second["actor"].get("lineage"):
        return None
    if (
        first.get("outcome")
        and first["outcome"] == second.get("outcome")
        and not common.intersection(near._terms(first["title"] + " " + second["title"]))
    ):
        return None
    return "shared_terms", "Shared words can refer to different work."


def _links(loaded: near.Loaded, record: str, titled: Mapping[str, near.Row] | None = None) -> Iterator[Link]:
    """The links of a record. `titled`: the same items with other words, for the names that the same links have once those are erased."""
    items = loaded.items
    if record not in loaded.terms:
        raise MapRefused("unknown_ref", NO_REF)
    chosen = items[record]
    own = _sources(items, record)
    if not own:
        return

    def link(
        start: str,
        end: str,
        title: str,
        sources: list[str],
        standing: str,
        basis: str,
        why: str,
        terms: list[str],
        edge: str | None = None,
    ) -> Link:
        versions = [
            (ref, items[ref].get("rev"), items[ref].get("revision"), (titled or items)[ref]["title"])
            for ref in sorted({start, end, *sources})
        ]
        return Link(
            link=_digest([versions, edge]),
            from_id=start,
            to_id=end,
            title=title,
            standing=standing,
            basis=basis,
            terms=terms,
            why=why,
            sources=sources,
            event=0,
        )

    cited = set(near._cites(chosen))
    for ref in sorted(cited):
        if "locator" in items[ref]:
            yield link(record, ref, items[ref]["title"], [ref], "exact", "stored_id", "Cited by ID", [])
    joined = set()
    for edge in loaded.edges.values():
        start, end = edge["from_id"], edge["to_id"]
        if record not in (start, end) and (start not in cited or "locator" not in items[start]):
            continue
        if edge["standing"] == "suggested" and edge["relation"] != "delivers":
            continue
        other = start if end == record else end
        sources = _sources(items, start, end, *edge["evidence"])
        if not sources:
            continue
        joined.add(other)
        reason = edge["relation"].replace("_", " ")
        if edge["reason"]:
            reason += " · " + edge["reason"]
        yield link(
            start,
            end,
            items[other]["title"],
            sources,
            edge["standing"],
            edge["basis"],
            near._clip(reason, wire.MAP_LINE_MAX),
            [],
            edge["id"] + str(edge["rev"]),
        )

    for ref, common in near.shared_terms(loaded.terms[record], loaded.terms):
        if ref == record or ref in joined or ref in cited or record in near._cites(items[ref]):
            continue
        first, second = sorted((record, ref))
        match = _match(items[first], items[second], common)
        if not match:
            continue
        other_sources = _sources(items, ref)
        if not other_sources or not set(own).isdisjoint(other_sources) or len(own) + len(other_sources) > wire.MAP_EVIDENCE_MAX:
            continue
        basis, why = match
        terms = sorted(word for word in common if len(word) <= wire.MAP_LINE_MAX)[:MAP_LINK_TERMS_MAX]
        if basis == "shared_terms" and len(terms) < 2:
            continue
        yield link(first, second, items[ref]["title"], sorted(own + other_sources), "suggested", basis, why, terms)


def _latest(conn: sqlite3.Connection, project: str, keys: list[str]) -> dict[str, sqlite3.Row]:
    rows = conn.execute(
        "SELECT link, action, MAX(event) AS event FROM map_link_events WHERE project = ? "
        "AND link IN (SELECT value FROM json_each(?)) GROUP BY link",
        (project, compact_json(keys)),
    )
    return {row["link"]: row for row in rows}


def _corrected(call: MapCall, links: list[Link]) -> list[Link]:
    """The links with what the operator made of each."""
    with call.rack.store.db.read() as conn:
        latest = _latest(conn, call.project.id, [row["link"] for row in links])
    for row in links:
        event = latest.get(row["link"])
        if event:
            row["event"] = event["event"]
            row["standing"] = {"confirm": "confirmed", "reject": "rejected", "hide": "hidden", "undo": "suggested"}[
                event["action"]
            ]
    return links


def deliveries(call: MapCall, records: Iterable[str], target: str) -> dict[str, tuple[str, Link]]:
    """What is suggested, and what the operator made of it, of each run step that may deliver the plan step `target`. By that run step, with
    a record of it that `correct_link` can be asked about."""
    loaded = _load(call)
    found: dict[str, tuple[str, Link]] = {}
    for record in records:
        for row in _links(loaded, record) if record in loaded.terms else ():
            if row["to_id"] == target and row["standing"] == "suggested" and row["from_id"].startswith("src-"):
                found.setdefault(row["from_id"], (record, row))
    _corrected(call, [row for _record, row in found.values()])
    return found


def suggest_links(call: MapCall, record: str, dismissed: bool = False) -> tuple[int, list[Link]]:
    loaded = _load(call)
    links = _corrected(call, list(_links(loaded, record)))
    shown = [row for row in links if dismissed == (row["standing"] in ("hidden", "rejected"))]
    call.check_on()
    shown.sort(key=lambda row: (row["standing"] == "suggested", -row["event"], row["basis"] == "shared_terms"))
    return loaded.rev, shown


def correct_link(call: MapCall, asked: Correction) -> int:
    """Recompute from the open project, then compare both revisions under the write lock."""
    store, project = call.rack.store, call.project.id
    key, action = asked["link"], asked["action"]
    digest = _digest(sorted(asked.items()))
    loaded = _load(call)
    row = next((row for row in _links(loaded, asked["record"]) if row["link"] == key), None)
    call.check_on()
    with writing(store.db) as conn:
        if switched_on_in(conn, project) != call.project:
            raise MapRefused("unknown_project", "the project changed")
        pressed = conn.execute(
            "SELECT event, asked FROM map_link_events WHERE project = ? AND press = ?", (project, asked["press"])
        ).fetchone()
        if pressed:
            if pressed["asked"] != digest:
                raise MapRefused("press_conflict", "this press was used for another correction")
            return pressed["event"]
        rev = conn.execute("SELECT MAX(rev) FROM map_events WHERE project = ?", (project,)).fetchone()[0]
        if not row or rev != loaded.rev:
            raise MapRefused("unknown_ref", NO_REF)
        last = _latest(conn, project, [key]).get(key)
        previous = last["event"] if last else 0
        changed = last is not None and last["action"] != "undo"
        if row["standing"] != "suggested" or asked["if_event"] != previous or changed != (action == "undo"):
            raise MapRefused("bad_transition", "refresh the links before correcting this match")
        event = (conn.execute("SELECT MAX(event) FROM map_link_events WHERE project = ?", (project,)).fetchone()[0] or 0) + 1
        if event > MAP_EVENTS_MAX:
            raise MapRefused("full", "this project has all the link corrections it may have")
        conn.execute(
            "INSERT INTO map_link_events (project,event,at,press,asked,link,from_id,to_id,basis,map_rev,previous,action) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                project,
                event,
                int(store.clock()),
                asked["press"],
                digest,
                key,
                row["from_id"],
                row["to_id"],
                row["basis"],
                rev,
                previous,
                action,
            ),
        )
        return event
