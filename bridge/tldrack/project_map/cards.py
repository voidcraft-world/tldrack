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
did: that is for whoever opens the card (`card_links.py`).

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
MAP_CARD_EVIDENCE_MAX = 17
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


# ── How a card stands, its conversation's messages, and a list of cards ───────────────────────────────────────────

MAP_CARD_ENDS = ("report", "merge", "turn")
MAP_CARD_WAITS = (
    "turn",
    "step",
    "unindexed",
    "ledger",
    "open_pr",
    "other_commit",
    "unproven",
    "abandoned",
    "unread",
    "full",
)
MAP_CARD_DOUBTS = ("changed", "removed", "unreadable")
MAP_TURN_MESSAGES_MAX = 40
MAP_TURN_ROLES = ("human", "agent", "machine", "peer")


class CardEnding(TypedDict):
    standing: str
    by: str | None
    source: str | None
    wait: str | None
    doubt: str | None


class CardRow(TypedDict):
    id: str
    rev: int
    title: str
    standing: str | None
    effective_at: int | None
    observed_at: int


class SessionRequest(TypedDict):
    op: str
    project: str
    card: str


class SessionReply(TypedDict):
    project: wire.ProjectRef
    card: str
    source: wire.SourceRef
    ending: CardEnding | None
    coverage: wire.Coverage
    turns: int
    place: int | None
    resumed: int
    asked_at: int | None
    ended_at: int | None
    cards: list[CardRow]
    cut: bool


class WordsRequest(TypedDict):
    op: str
    project: str
    source: str


class TurnMessage(TypedDict):
    seq: int
    role: str
    at: int | None
    text: str
    cut: bool


class WordsReply(TypedDict):
    project: wire.ProjectRef
    source: wire.SourceRef
    coverage: wire.Coverage
    messages: list[TurnMessage]
    cut: bool


class CardsRequest(TypedDict, total=False):
    op: str
    project: str
    title: str | None
    evidence: str | None
    since: int | None
    until: int | None
    limit: int
    rev: int
    before: int


class CardsReply(TypedDict):
    project: wire.ProjectRef
    rev: int
    cards: list[CardRow]
    next_before: int | None


def check_session_request(value: object) -> SessionRequest:
    asked = wire._fields("request", value, SessionRequest)
    wire._one_of("request.op", asked["op"], ("session",))
    wire._match("request.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    wire._record_id("request.card", asked["card"], "result")
    return cast(SessionRequest, asked)


def check_words_request(value: object) -> WordsRequest:
    asked = wire._fields("request", value, WordsRequest)
    wire._one_of("request.op", asked["op"], ("words",))
    wire._match("request.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    wire._match("request.source", asked["source"], wire.MAP_SOURCE_ID_RE)
    return cast(WordsRequest, asked)


def check_cards_request(value: object) -> CardsRequest:
    at = "request"
    said = {"limit": wire.MAP_PAGE_DEFAULT, **wire._object(at, value)}
    asked = wire._fields(at, said, CardsRequest, optional=("rev", "before"))
    wire._one_of(f"{at}.op", asked["op"], ("cards",))
    wire._match(f"{at}.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    for name in ("title", "evidence"):
        if asked[name] is not None:
            wire._line(f"{at}.{name}", asked[name], wire.MAP_LINE_MAX)
    for name in ("since", "until"):
        wire._maybe(f"{at}.{name}", asked[name], wire._at)
    wire._page_of(at, asked)
    if asked["since"] is not None and asked["until"] is not None and asked["since"] > asked["until"]:
        raise MapInvalid(f"{at}.until", "is not before it starts")
    return cast(CardsRequest, asked)


def check_session_reply(value: object) -> SessionReply:
    reply = wire._fields("reply", value, SessionReply)
    wire._record_id("reply.card", reply["card"], "result")
    _turn_of("reply", reply)
    wire._maybe("reply.ending", reply["ending"], _ending)
    wire._coverage("reply.coverage", reply["coverage"])
    for name in ("turns", "resumed"):
        wire._whole(f"reply.{name}", reply[name], 0, wire.MAP_REV_MAX)
    wire._maybe("reply.place", reply["place"], wire._rev)
    for name in ("asked_at", "ended_at"):
        wire._maybe(f"reply.{name}", reply[name], wire._at)
    ids = [_row(at, item)["id"] for at, item in wire._items("reply.cards", reply["cards"], most=wire.MAP_PAGE_MAX)]
    wire._bool("reply.cut", reply["cut"])
    if wire._was_read(reply["coverage"]) != (reply["place"] is not None):
        raise MapInvalid("reply.place", "is there for a turn that was found, and for no other")
    if reply["place"] is not None and reply["place"] > reply["turns"]:
        raise MapInvalid("reply.place", "is one of the turns")
    wire._distinct("reply.cards", ids)
    if reply["card"] not in ids:
        raise MapInvalid("reply.cards", "has the card that was asked about")
    return cast(SessionReply, reply)


def check_words_reply(value: object) -> WordsReply:
    reply = wire._fields("reply", value, WordsReply)
    _turn_of("reply", reply)
    wire._coverage("reply.coverage", reply["coverage"])
    last = -1
    for at, item in wire._items("reply.messages", reply["messages"], most=MAP_TURN_MESSAGES_MAX):
        said = wire._fields(at, item, TurnMessage)
        wire._whole(f"{at}.seq", said["seq"], 0, wire.MAP_REV_MAX)
        wire._one_of(f"{at}.role", said["role"], MAP_TURN_ROLES)
        wire._maybe(f"{at}.at", said["at"], wire._at)
        wire._words(f"{at}.text", said["text"])
        wire._bool(f"{at}.cut", said["cut"])
        if said["seq"] <= last:
            raise MapInvalid(f"{at}.seq", "is oldest first")
        last = said["seq"]
    wire._bool("reply.cut", reply["cut"])
    if reply["messages"] and not wire._was_read(reply["coverage"]):
        raise MapInvalid("reply.messages", "are of a turn that was read")
    return cast(WordsReply, reply)


def check_cards_reply(value: object) -> CardsReply:
    reply = wire._fields("reply", value, CardsReply)
    wire.check_project(reply["project"], "reply.project")
    wire._whole("reply.rev", reply["rev"], 0, wire.MAP_REV_MAX)
    rows = [_row(at, item) for at, item in wire._items("reply.cards", reply["cards"], most=wire.MAP_PAGE_MAX)]
    wire._maybe("reply.next_before", reply["next_before"], wire._rev)
    last = reply["rev"] + 1
    for place, row in enumerate(rows):
        if row["rev"] >= last:
            raise MapInvalid(f"reply.cards.{place}.rev", "is newest first, and not newer than the view")
        last = row["rev"]
    wire._distinct("reply.cards", [row["id"] for row in rows])
    if reply["next_before"] is not None and reply["next_before"] > (rows[-1]["rev"] if rows else reply["rev"]):
        raise MapInvalid("reply.next_before", "is no newer than the last card")
    return cast(CardsReply, reply)


def _turn_of(at: str, reply: Mapping[str, Any]) -> None:
    project = wire.check_project(reply["project"], f"{at}.project")
    source = wire.check_source(reply["source"], f"{at}.source")
    if source["locator"]["kind"] != "turn":
        raise MapInvalid(f"{at}.source.locator.kind", "is a turn")
    if source["project"] != project["id"]:
        raise MapInvalid(f"{at}.source.project", "is the one project of the reply")


def _ending(at: str, value: object) -> None:
    said = wire._fields(at, value, CardEnding)
    wire._one_of(f"{at}.standing", said["standing"], wire.MAP_CARD_STANDINGS)
    for name, among in (("by", MAP_CARD_ENDS), ("wait", MAP_CARD_WAITS), ("doubt", MAP_CARD_DOUBTS)):
        if said[name] is not None:
            wire._one_of(f"{at}.{name}", said[name], among)
    if said["source"] is not None:
        wire._match(f"{at}.source", said["source"], wire.MAP_SOURCE_ID_RE)
    settled = said["standing"] == "settled"
    if settled != (said["by"] is not None):
        raise MapInvalid(f"{at}.by", "says what settled a card, and no other")
    if (said["by"] is None) != (said["source"] is None):
        raise MapInvalid(f"{at}.source", "is what settled it")
    if settled != (said["wait"] is None):
        raise MapInvalid(f"{at}.wait", "says what a provisional card waits for, and no other")
    if said["doubt"] is not None and not settled:
        raise MapInvalid(f"{at}.doubt", "is of what settled a card")


def _row(at: str, value: object) -> CardRow:
    said = wire._fields(at, value, CardRow)
    wire._record_id(f"{at}.id", said["id"], "result")
    wire._rev(f"{at}.rev", said["rev"])
    wire._line(f"{at}.title", said["title"], wire.MAP_LINE_MAX)
    if said["standing"] is not None:
        wire._one_of(f"{at}.standing", said["standing"], wire.MAP_CARD_STANDINGS)
    wire._maybe(f"{at}.effective_at", said["effective_at"], wire._at)
    wire._at(f"{at}.observed_at", said["observed_at"])
    return cast(CardRow, said)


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
