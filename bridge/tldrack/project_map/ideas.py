"""An idea that somebody keeps: how it starts, and each decision about it.

- `pin_idea` is the operator's: a question with where it was found. It is open at once.
- `propose_idea` is a session's draft. It waits, `proposed`, until the operator accepts it, parks it or declines it.
- `decide_idea` is the operator's decision, at the revision that was read. Undoing one is another, `reopen`.

Each is one event of the store, and nothing edits an event. So the versions of an idea are its history: who made it what it was then,
when, and why. A reason is of the decision that gave it, and the next one does not take it over.

NOTHING BUT `settle` SETTLES ONE. A merge, a report that answers it and a link that says so are reasons to ask the operator, who then
says where that holds and why. No link changes a state, and the store takes an idea from nobody but the operator and a session.

WHOSE WORDS THEY ARE. What the operator writes is kept as it was written, and nothing that is read, read again or purged changes it. It
names its source and has no copy of it, so it stays when the source is gone. What a session writes may quote what it read: secrets are
taken out before it is kept, and `store.py` § DRAFTED lets it be purged with its source, also once it was accepted.

WHERE IT WAS FOUND (`origin`) is any source of the project, and it never changes.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from tldrack.project_map.run_sources import NOTHING_SHOWN, shown_line, shown_scope, shown_words
from tldrack.project_map.store import Item, Kept, MapEvent, MapRefused, MapStore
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
