"""An idea that somebody keeps: how it starts, and each decision about it.

- `pin_idea` is the operator's: a question with where it was found. It is open at once.
- `propose_idea` is a session's draft. It waits, `proposed`, until the operator accepts it, parks it or declines it.
- `decide_idea` is the operator's decision, at the revision that was read. Undoing one is another, `reopen`.

Each is one event of the store, and only an erase (`erase.py`) edits the words of one. So the versions of an idea are its history: who made it what it was then,
when, and why. A reason is of the decision that gave it, and the next one does not take it over.

NOTHING BUT `settle` SETTLES ONE. A merge, a report that answers it and a link that says so are reasons to ask the operator, who then
says where that holds and why. No link changes a state, and the store takes an idea from nobody but the operator and a session.

WHOSE WORDS THEY ARE. What the operator writes is kept as it was written, and nothing that is read, read again or purged changes it. It
names its source and has no copy of it, so it stays when the source is gone. What a session writes may quote what it read: secrets are
taken out before it is kept, and `store.py` § DRAFTED lets it be purged with its source, also once it was accepted.

WHERE IT WAS FOUND (`origin`) is any source of the project, and it never changes.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from typing import Any, TypedDict, cast

from tldrack.findings import compact_json
from tldrack.project_map import wire
from tldrack.project_map.access import NO_REF
from tldrack.project_map.goals import MAP_GOALS_OPEN, Goal, roadmap_of
from tldrack.project_map.ops import MapCall
from tldrack.project_map.run_sources import NOTHING_SHOWN, shown_line, shown_scope, shown_words
from tldrack.project_map.store import Item, Kept, MapEvent, MapRefused, MapStore, _digest, _newest, switched_on_in, writing
from tldrack.project_map.wire import DecideRequest, EditRequest, Idea, KeepRequest, idea_next, idea_reasoned

_OPERATOR: Mapping[str, str] = {"kind": "operator"}


def pin_idea(store: MapStore, project: str, asked: KeepRequest) -> Kept:
    """Keep the operator's idea, in the operator's words."""
    said = {name: asked[name] for name in ("title", "detail", "test", "owner", "scope", "revisit")}
    return _keep(store, project, asked, "open", _OPERATOR, said)


def propose_idea(store: MapStore, project: str, actor: Mapping[str, str], asked: KeepRequest) -> Kept:
    """Keep a session's draft. `actor` is the session, as its pane proved it."""
    owner, scope = asked["owner"], asked["scope"]
    said = {
        "title": shown_line(asked["title"], NOTHING_SHOWN),
        "detail": shown_words(asked["detail"]),
        "test": shown_words(asked["test"]),
        "owner": shown_line(owner, NOTHING_SHOWN) if owner is not None else None,
        "scope": shown_scope(scope) if scope is not None else None,
        "revisit": shown_words(asked["revisit"]),
    }
    return _keep(store, project, asked, "proposed", actor, said)


def edit_idea(store: MapStore, project: str, asked: EditRequest) -> Kept:
    """Patch only the operator's changes. An unchanged draft field may have been purged since the last read."""

    def edited(item: Item) -> Mapping[str, Any]:
        return {**cast(Idea, item), **asked["changes"], "actor": _OPERATOR}

    event = MapEvent("idea", edited, _OPERATOR, subject=asked["idea"], if_rev=asked["if_rev"], press=asked["press"], asked=asked)
    return store.append_event(project, event)


def decide_idea(store: MapStore, project: str, asked: DecideRequest) -> Kept:
    """Make an idea what the operator decided. One that does not apply to the state it is in is `bad_transition`."""

    def decided(item: Item) -> Mapping[str, Any]:
        idea = cast(Idea, item)
        state = idea_next(idea["state"], asked["decision"])
        if state is None:
            raise MapRefused("bad_transition", f"that does not apply to an idea that is {idea['state']}")
        after = {**idea, "state": state, "actor": _OPERATOR, "reason": asked["reason"]}
        if idea_reasoned(asked["decision"]):
            after["revisit"] = asked["revisit"]
            after["scope"] = asked["scope"] or idea["scope"]
            after["evidence"] = asked["evidence"] or idea["evidence"]
        return after

    event = MapEvent("idea", decided, _OPERATOR, subject=asked["idea"], if_rev=asked["if_rev"], press=asked["press"], asked=asked)
    return store.append_event(project, event)


def _keep(
    store: MapStore, project: str, asked: KeepRequest, state: str, actor: Mapping[str, str], said: Mapping[str, Any]
) -> Kept:
    idea = {
        **said,
        "kind": "idea",
        "state": state,
        "actor": actor,
        "origin": asked["origin"],
        "evidence": asked["evidence"],
        "effective_at": None,
        "reason": None,
    }
    return store.append_event(project, MapEvent("idea", idea, actor, press=asked["press"], asked=asked))


# Links have no place in the shared index, project clock or either endpoint's history. The latest event wins.
# Its request digest identifies the precise link that was shown, so removal needs no access to the target,
# and an old button cannot remove a later link between the same two records.
class LinkedFinding(TypedDict):
    id: str
    state: str
    title: str
    actor: str
    reason: str | None


class FindingLink(TypedDict):
    link: str
    finding: LinkedFinding | None


class Question(TypedDict):
    idea: Idea
    goals: dict[str, str]
    findings: list[FindingLink]


class IdeaLinks(TypedDict):
    project: str
    idea: str
    goals: list[Goal]
    questions: list[Question]
    findings_on: bool


class LinkReceipt(TypedDict):
    ok: bool
    replayed: bool


def _on(call: MapCall) -> bool:
    call.check_on()
    return call.rack.tried is not None and call.rack.tried.on("finding")


def _findings(call: MapCall, conn: sqlite3.Connection, ids: set[str]) -> dict[str, LinkedFinding]:
    """Only independent reports of the project's own runs, from the recorded lead or worker. Never follow a
    grouping into another report. A decision belongs to this finding even if the problem has since been regrouped."""
    if not ids or not _on(call):
        return {}
    runs = [run.id for run in call.rack.index.runs_of(call.project.id)]
    if not _on(call):
        return {}
    rows = conn.execute(
        """SELECT f.id, f.state, json_extract(f.made, '$.description') AS title,
                  json_extract(f.made, '$.author.name') AS author,
                  json_extract(d.entry, '$.actor.kind') AS actor, json_extract(d.entry, '$.reason') AS reason
           FROM findings f JOIN lead_runs r ON r.id = json_extract(f.made, '$.run.id')
           LEFT JOIN lead_steps s ON s.run_id = r.id AND s.step_id = json_extract(f.made, '$.run.step')
           LEFT JOIN finding_entries d ON d.finding = f.seq AND d.rev = (
               SELECT MAX(e.rev) FROM finding_entries e WHERE e.finding = f.seq AND json_extract(e.entry, '$.kind') = 'decided')
           WHERE f.id IN (SELECT value FROM json_each(?)) AND r.id IN (SELECT value FROM json_each(?))
             AND json_extract(f.made, '$.author.kind') = 'agent'
             AND ((json_extract(f.made, '$.run.step') IS NULL AND r.lead_identity = json_extract(f.made, '$.source.lineage'))
                  OR s.worker_lineage = json_extract(f.made, '$.source.lineage'))""",
        (compact_json(sorted(ids)), compact_json(runs)),
    )
    return {
        row["id"]: LinkedFinding(
            id=row["id"],
            state=row["state"],
            title=shown_line(row["title"], NOTHING_SHOWN),
            actor=row["actor"] or shown_line(row["author"], "agent"),
            reason=shown_words(row["reason"]),
        )
        for row in rows
    }


def _links(conn: sqlite3.Connection, project: str) -> dict[tuple[str, str], str]:
    rows = conn.execute(
        """SELECT idea, target, asked FROM map_idea_links
           WHERE event IN (SELECT MAX(event) FROM map_idea_links WHERE project = ? GROUP BY idea, target)
           AND action = 'linked' ORDER BY event""",
        (project,),
    )
    return {(idea, target): asked for idea, target, asked in rows}


def goals_of_ideas(store: MapStore, project: str) -> dict[str, list[str]]:
    """The goals that the operator linked each idea of a project to, over or not. For the operator alone."""
    with store.db.read() as conn:
        links = _links(conn, project)
    found: dict[str, list[str]] = {}
    for idea, target in links:
        if target.startswith("goal-"):
            found.setdefault(idea, []).append(target)
    return found


def idea_links(call: MapCall, asked: Mapping[str, Any]) -> IdeaLinks:
    """The selected question and the others linked to any of its goals, even outside the current IDEAS page."""
    project, idea = call.project.id, asked["idea"]
    store = call.rack.store
    with store.db.read() as conn:
        links = _links(conn, project)
        own = {target for ref, target in links if ref == idea and target.startswith("goal-")}
        related = dict.fromkeys([idea, *(ref for ref, target in links if target in own)])
        defects = _findings(call, conn, {target for ref, target in links if ref in related and target.startswith("f-")})
    view = store.read_as_of(project)
    records = view.items(list(related))
    if idea not in records:
        raise MapRefused("unknown_ref", NO_REF)
    questions = {ref: Question(idea=cast(Idea, records[ref]), goals={}, findings=[]) for ref in related}
    for (ref, target), link in links.items():
        if ref not in questions:
            continue
        if target in own:
            questions[ref]["goals"][target] = link
        elif target.startswith("f-"):
            questions[ref]["findings"].append(FindingLink(link=link, finding=defects.get(target)))
    goals = roadmap_of(view.own("goals")).listed()
    on = _on(call)
    if not on:
        for question in questions.values():
            for entry in question["findings"]:
                entry["finding"] = None
    return IdeaLinks(project=project, idea=idea, goals=goals, questions=list(questions.values()), findings_on=on)


def link_idea(call: MapCall, asked: Mapping[str, Any]) -> LinkReceipt:
    return _change_link(call, asked, asked["goal"])


def attach_finding(call: MapCall, asked: Mapping[str, Any]) -> LinkReceipt:
    return _change_link(call, asked, asked["finding"])


def remove_idea_link(call: MapCall, asked: Mapping[str, Any]) -> LinkReceipt:
    return _change_link(call, asked, None)


def _change_link(call: MapCall, asked: Mapping[str, Any], target: str | None) -> LinkReceipt:
    store, project, idea = call.rack.store, call.project.id, asked["idea"]
    view = store.read_as_of(project)
    current = cast("Idea | None", view.items([idea]).get(idea))
    if current is None:
        raise MapRefused("unknown_ref", NO_REF)
    goal = roadmap_of(view.own("goals")).goals.get(asked["goal"]) if "goal" in asked else None
    digest = "sha256:" + _digest(asked)
    with writing(store.db) as conn:
        switched_on_in(conn, project)
        if "finding" in asked and asked["finding"] not in _findings(call, conn, {asked["finding"]}):
            raise MapRefused("unknown_ref", NO_REF)
        pressed = conn.execute(
            "SELECT asked FROM map_idea_links WHERE project = ? AND press = ?", (project, asked["press"])
        ).fetchone()
        if pressed:
            if pressed["asked"] != digest:
                raise MapRefused("press_conflict", "this press was used for another link")
            return LinkReceipt(ok=True, replayed=True)
        if _newest(conn, project)[0] != view.rev:
            raise MapRefused("bad_transition", "the project changed while linking, refresh and try again")
        if "goal" in asked and goal is None:
            raise MapRefused("unknown_ref", NO_REF)
        if current["rev"] != asked["if_rev"] or (goal and goal["rev"] != asked["goal_rev"]):
            raise MapRefused("stale_rev", "review the current idea and goal before linking", current)
        if goal and goal["state"] not in MAP_GOALS_OPEN:
            raise MapRefused("bad_transition", "this goal has ended or split")
        links = _links(conn, project)
        action = "removed" if target is None else "linked"
        if target is None:
            target = next((end for (ref, end), link in links.items() if ref == idea and link == asked["link"]), None)
            if target is None:
                return LinkReceipt(ok=True, replayed=True)
        elif (idea, target) in links:
            return LinkReceipt(ok=True, replayed=True)
        # Every event counts. Beyond the limit only live links can be removed, once each.
        elif (
            conn.execute("SELECT COUNT(*) FROM map_idea_links WHERE project = ?", (project,)).fetchone()[0] >= wire.MAP_REPLY_MAX
        ):
            raise MapRefused("full", "this project has all the idea link events it can hold")
        call.check_on()
        if "finding" in asked and not _on(call):
            raise MapRefused("unknown_ref", NO_REF)
        conn.execute(
            "INSERT INTO map_idea_links (project, idea, target, at, press, asked, action) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (project, idea, target, int(store.clock()), asked["press"], digest, action),
        )
        return LinkReceipt(ok=True, replayed=False)
