"""A card: what a turn says came of its own work, as a `result` of its project that has a `card` on it.

THE WIRE is `schemas/src/map-cards.ts`: see the notes there. This is its Python twin, and `project_map/wire.py` has the card itself.
Both languages replay `schemas/tests/fixtures/map-cards.json`.

`save_card` stores one. It takes who, where and which turn as facts: `card_routes.py` proved them.

ONE TURN, ONE CARD. A card's id is made of the project, the conversation and the turn, and not of its session's name, which is used
again. So a turn finds only its own. The same words again are the same card as it is, and other words are a new revision of it: the
history has what it said first. A `press` is held to its turn too, so an old request that is sent again in a later turn is refused.

WHAT IT RESTS ON. The turn is its first evidence, and then the step of a LEAD run that the session works on, or the run that it leads.
So a card is on the page of its run with nothing more to do, once somebody opens that. What the writer cites comes after, and is only
taken when this project has it.

PROVISIONAL is all that a session can make a card (`store.py` holds that). Nothing here waits for the turn to end or looks at whether it
did: that is for whoever opens the card.

A writer's words are cleaned like every other text of the map: a secret is taken out. A path or a link with one in it is refused, for
what is left would name something else.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, TypedDict, cast

from tldrack.checklists import LINEAGE
from tldrack.findings import FINDING_SUBMISSION_ID_RE, is_link
from tldrack.project_map import wire
from tldrack.project_map.run_sources import (
    NOTHING_SHOWN,
    cleaned,
    record_id,
    shown_line,
    shown_scope,
    shown_words,
    turn_source,
    work_sources,
)
from tldrack.project_map.store import Kept, MapEvent, MapRefused, MapStore, what_was_read
from tldrack.project_map.wire import MapInvalid
from tldrack.turn_witness import RunningTurn

MAP_CARD_ROUTE = "/turn/result"
MAP_CARD_EVIDENCE_MAX = 18
MAP_CARD_REFUSALS: Mapping[str, int] = MappingProxyType({"not_main": 403, "no_turn": 409, "unproven_turn": 409})
REFUSALS: Mapping[str, int] = MappingProxyType({**wire.MAP_REFUSALS, **MAP_CARD_REFUSALS})

#: How often a card is written anew when another request of its turn came between the read and the write.
TRIES = 3


class CardWrite(TypedDict):
    press: str
    title: str
    outcome: str
    how: str
    weakest: str
    next: wire.CardNext | None
    scope: wire.Scope | None
    pr: str | None
    evidence: list[str]


class CardReceipt(TypedDict):
    ok: bool
    project: wire.ProjectRef
    card: str
    rev: int
    replayed: bool


class CardError(TypedDict, total=False):
    ok: bool
    code: str
    error: str
    reason: str


class CardRequest(TypedDict):
    op: str
    project: str
    card: str


class CardReply(TypedDict):
    project: wire.ProjectRef
    card: wire.Result
    sources: list[wire.SourceRef]
    absent: list[wire.Absent]


# ── The wire ──────────────────────────────────────────────────────────────────────────────────────────────────────


def check_write(value: object) -> CardWrite:
    at = "request"
    said = wire._fields(at, value, CardWrite)
    wire._match(f"{at}.press", said["press"], FINDING_SUBMISSION_ID_RE)
    wire._line(f"{at}.title", said["title"], wire.MAP_LINE_MAX)
    for name in ("outcome", "how", "weakest"):
        wire._words(f"{at}.{name}", said[name])
    wire._maybe(f"{at}.next", said["next"], wire.check_card_next)
    wire._maybe(f"{at}.scope", said["scope"], wire._scope)
    if said["pr"] is not None and not is_link(said["pr"]):
        raise MapInvalid(f"{at}.pr", "is a plain https link")
    wire._items(f"{at}.evidence", said["evidence"], most=MAP_CARD_EVIDENCE_MAX)
    wire._evidence(f"{at}.evidence", said["evidence"])
    return cast(CardWrite, said)


def check_receipt(value: object) -> CardReceipt:
    reply = wire._fields("reply", value, CardReceipt)
    if reply["ok"] is not True:
        raise MapInvalid("reply.ok", "is true")
    wire.check_project(reply["project"], "reply.project")
    wire._record_id("reply.card", reply["card"], "result")
    wire._rev("reply.rev", reply["rev"])
    wire._bool("reply.replayed", reply["replayed"])
    return cast(CardReceipt, reply)


def check_error(value: object) -> CardError:
    reply = wire._fields("reply", value, CardError, optional=("reason",))
    if reply["ok"] is not False:
        raise MapInvalid("reply.ok", "is false")
    wire._one_of("reply.code", reply["code"], tuple(REFUSALS))
    wire._line("reply.error", reply["error"], wire.FINDING_ERROR_MAX)
    if "reason" in reply:
        wire._one_of("reply.reason", reply["reason"], wire.MAP_SCOPE_REASONS)
    if (reply["code"] == "unplaced") != ("reason" in reply):
        raise MapInvalid("reply.reason", "comes with an unplaced project, and with no other refusal")
    return cast(CardError, reply)


def check_request(value: object) -> CardRequest:
    asked = wire._fields("request", value, CardRequest)
    wire._one_of("request.op", asked["op"], ("card",))
    wire._match("request.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    wire._record_id("request.card", asked["card"], "result")
    return cast(CardRequest, asked)


def check_reply(value: object) -> CardReply:
    reply = wire._fields("reply", value, CardReply)
    project = wire.check_project(reply["project"], "reply.project")
    wire._kind("reply.card", reply["card"], ("result",))
    card = wire.check_record(reply["card"], "reply.card")
    sources = [
        wire.check_source(item, at) for at, item in wire._items("reply.sources", reply["sources"], most=wire.MAP_EVIDENCE_MAX)
    ]
    for at, item in wire._items("reply.absent", reply["absent"], most=wire.MAP_EVIDENCE_MAX):
        wire._absent(at, item)
    if card["project"] != project["id"]:
        raise MapInvalid("reply.card.project", "is the one project of the reply")
    for place, source in enumerate(sources):
        if source["project"] != project["id"]:
            raise MapInvalid(f"reply.sources.{place}.project", "is the one project of the reply")
    held = [item["id"] for item in (*sources, *reply["absent"])]
    wire._distinct("reply.absent", held)
    for place, ref in enumerate(card["evidence"]):
        if ref not in held:
            raise MapInvalid(f"reply.card.evidence.{place}", "is in the reply, or in its absent")
    return cast(CardReply, reply)


# ── A card is kept ────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Work:
    """The LEAD run that a session leads (`step` None), or the step of one that it works on, as the rack's store has them."""

    run: Mapping[str, Any]
    step: Mapping[str, Any] | None


def card_id(project: str, turn: RunningTurn) -> str:
    return record_id("result", project, "turn", turn.conversation, turn.turn)


def save_card(
    store: MapStore, project: str, *, actor: Mapping[str, str], turn: RunningTurn, work: Work | None, asked: CardWrite
) -> Kept:
    """Keep what `turn` says came of it (module note)."""
    if not LINEAGE.fullmatch(turn.conversation):
        raise MapInvalid("request", "comes from a conversation that has an id")
    now = int(store.clock())
    sources = [turn_source(project, turn.conversation, turn.turn, now)]
    if work is not None:
        sources += work_sources(project, work.run, work.step, now)
    # A step is of its run, so it is enough: the run is there for the page that opens from it.
    rests_on = [sources[0]["id"], *([sources[-1]["id"]] if work is not None else [])]
    said = _said(asked, rests_on, actor)
    subject = card_id(project, turn)
    read = [what_was_read(source) for source in sources]
    tries = TRIES
    while True:
        current = store.read_as_of(project).items([subject]).get(subject)
        if current is not None and all(current.get(name) == value for name, value in said.items()):
            return Kept(current, cast(wire.Result, current)["rev"], replayed=True)
        event = MapEvent(
            "result",
            {**said, "effective_at": now},
            actor,
            subject=subject,
            if_rev=cast(wire.Result, current)["rev"] if current is not None else 0,
            press=asked["press"],
            asked={"said": asked, "turn": [turn.conversation, turn.turn]},
        )
        try:
            return store.append_events(project, [*read, event])[-1]
        except MapRefused as refused:
            tries -= 1
            if refused.code != "stale_rev" or not tries:
                raise


def _said(asked: CardWrite, rests_on: list[str], actor: Mapping[str, str]) -> dict[str, Any]:
    """What is asked, as the result that is stored."""
    after, scope = asked["next"], asked["scope"]
    if asked["pr"] is not None and cleaned(asked["pr"]) != asked["pr"]:
        raise MapInvalid("request.pr", "has no secret in it")
    return {
        "kind": "result",
        "title": shown_line(asked["title"], NOTHING_SHOWN),
        "actor": {**actor},
        "scope": shown_scope(scope) if scope is not None else None,
        "reason": None,
        "revisit": None,
        "evidence": list(dict.fromkeys([*rests_on, *asked["evidence"]])),
        "proof": {"kind": "claim", "pr": asked["pr"]},
        "outcome": _clean(asked["outcome"]),
        "limits": _clean(asked["weakest"]),
        "card": {
            "standing": "provisional",
            "how": _clean(asked["how"]),
            "next": None
            if after is None
            else {
                "decision": _clean(after["decision"]),
                "changes": _maybe_clean(after["changes"]),
                "unless": _maybe_clean(after["unless"]),
            },
        },
    }


def _clean(text: str) -> str:
    return shown_words(text) or NOTHING_SHOWN


def _maybe_clean(text: str | None) -> str | None:
    return None if text is None else _clean(text)
