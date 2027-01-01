"""What is worth reading today of a project: the ops, what answers them, and the checks of both.

THE WIRE is `schemas/src/map-digest.ts`, which owns every shape and when a page sends what: see the notes there. This is its Python
twin. `schemas/tests/twins.test.ts` pins the constants and the fields, and both replay `schemas/tests/fixtures/map-digest.json`. What is
worth reading and how a day's slots are taken: owned by `digest.py`, see the note there.

THE OPERATOR'S ALONE. What was shown and what was seen is where they looked, and the day's count says something of every project. So no
session's pane is answered, whatever else it carries, and nothing here changes what one reads: a receipt is no event of the project.

NO REPLY SAYS HOW MANY SLOTS ARE USED. One project can hold fewer than the limit for many reasons, and it is not told which.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any, TypedDict, cast

from tldrack.project_map import wire
from tldrack.project_map.access import NO_REF
from tldrack.project_map.digest import (
    MAP_WORTH_KINDS,
    DigestSlots,
    Worth,
    local_day,
    worth_of,
    worth_reading,
)
from tldrack.project_map.ops import MapCall, Op
from tldrack.project_map.return_point import still_open
from tldrack.project_map.store import MapRefused, MapView
from tldrack.wire_checks import Checks

MAP_DIGEST_MAX = 10
MAP_DAY_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
MAP_DIGEST_OPS: Mapping[str, str] = MappingProxyType(
    {"digest": "operator", "allocate_slots": "operator", "mark_seen": "operator", "digest_limit": "operator"}
)
NOT_A_SESSION = "what is worth reading today is the operator's: no session's pane is told"


class DigestRequest(TypedDict):
    op: str
    project: str


class SeenRequest(TypedDict):
    op: str
    project: str
    card: str
    rev: int


class LimitRequest(TypedDict):
    op: str
    limit: int


class WorthReason(TypedDict):
    kind: str
    text: str
    ref: str | None


class DigestEntry(TypedDict):
    card: wire.Result
    why: WorthReason
    shown_at: int
    seen_at: int | None


class DigestReply(TypedDict):
    project: wire.ProjectRef
    rev: int
    day: str
    limit: int
    entries: list[DigestEntry]


class SeenReply(TypedDict):
    ok: bool
    card: str
    seen_at: int | None
    replayed: bool


class LimitReply(TypedDict):
    ok: bool
    limit: int


_CHECKS = Checks(wire.MapInvalid)
_fields, _match, _whole, _bool, _one_of = _CHECKS.fields, _CHECKS.match, _CHECKS.whole, _CHECKS.boolean, _CHECKS.one_of


# ── A request ─────────────────────────────────────────────────────────────────────────────────────────────────────


def check_digest_request(value: object) -> Mapping[str, Any]:
    at = "request"
    said = _CHECKS.mapping(at, value)
    op = _one_of(f"{at}.op", said.get("op"), tuple(MAP_DIGEST_OPS))
    shapes: Mapping[str, type] = {"mark_seen": SeenRequest, "digest_limit": LimitRequest}
    asked = _fields(at, said, shapes.get(op, DigestRequest))
    if op == "digest_limit":
        _whole(f"{at}.limit", asked["limit"], 0, MAP_DIGEST_MAX)
        return asked
    _match(f"{at}.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    if op == "mark_seen":
        wire._record_id(f"{at}.card", asked["card"], "result")
        _whole(f"{at}.rev", asked["rev"], 1, wire.MAP_REV_MAX)
    return asked


# ── The replies ───────────────────────────────────────────────────────────────────────────────────────────────────


def check_digest_reply(value: object) -> DigestReply:
    reply = _fields("reply", value, DigestReply)
    project = wire.check_project(reply["project"], "reply.project")["id"]
    _count("reply.rev", reply["rev"])
    _match("reply.day", reply["day"], MAP_DAY_RE)
    _whole("reply.limit", reply["limit"], 0, MAP_DIGEST_MAX)
    entries = [(at, _entry(at, item)) for at, item in _CHECKS.items("reply.entries", reply["entries"], most=MAP_DIGEST_MAX)]
    for at, entry in entries:
        if entry["card"]["project"] != project:
            raise wire.MapInvalid(f"{at}.card.project", "is the one project of the reply")
        if entry["card"]["rev"] > reply["rev"]:
            raise wire.MapInvalid(f"{at}.card.rev", "is not newer than the view")
    _CHECKS.distinct("reply.entries", [entry["card"]["id"] for _at, entry in entries])
    if len(entries) > reply["limit"]:
        raise wire.MapInvalid("reply.entries", "are no more than the limit")
    return cast(DigestReply, reply)


def _entry(at: str, value: object) -> DigestEntry:
    entry = _fields(at, value, DigestEntry)
    wire._kind(f"{at}.card", entry["card"], ("result",))
    card = cast(wire.Result, wire.check_record(entry["card"], f"{at}.card"))
    why = _fields(f"{at}.why", entry["why"], WorthReason)
    _one_of(f"{at}.why.kind", why["kind"], MAP_WORTH_KINDS)
    wire._words(f"{at}.why.text", why["text"])
    if why["ref"] is not None:
        _match(f"{at}.why.ref", why["ref"], wire.MAP_RECORD_ID_RE)
    _count(f"{at}.shown_at", entry["shown_at"])
    if entry["seen_at"] is not None:
        _count(f"{at}.seen_at", entry["seen_at"])
    if card.get("card") is None:
        raise wire.MapInvalid(f"{at}.card.card", "is there: only a card is shown")
    if (why["kind"] == "trade_off") != (why["ref"] is None):
        raise wire.MapInvalid(f"{at}.why.ref", "is what a criterion or an assumption is about, and no trade-off has one")
    return cast(DigestEntry, entry)


def check_seen_reply(value: object) -> SeenReply:
    reply = _fields("reply", value, SeenReply)
    _ok(reply)
    wire._record_id("reply.card", reply["card"], "result")
    if reply["seen_at"] is not None:
        _count("reply.seen_at", reply["seen_at"])
    _bool("reply.replayed", reply["replayed"])
    if reply["replayed"] and reply["seen_at"] is None:
        raise wire.MapInvalid("reply.seen_at", "is there when that was kept before")
    return cast(SeenReply, reply)


def check_limit_reply(value: object) -> LimitReply:
    reply = _fields("reply", value, LimitReply)
    _ok(reply)
    _whole("reply.limit", reply["limit"], 0, MAP_DIGEST_MAX)
    return cast(LimitReply, reply)


def _ok(reply: Mapping[str, Any]) -> None:
    if reply["ok"] is not True:
        raise wire.MapInvalid("reply.ok", "is true")


def _count(at: str, value: object) -> None:
    _whole(at, value, 0, wire.MAP_REV_MAX)


# ── What answers ──────────────────────────────────────────────────────────────────────────────────────────────────


def _digest(call: MapCall, _asked: DigestRequest) -> DigestReply:
    return _today(call, local_day(call.rack.store.clock()))


def _allocate_slots(call: MapCall, _asked: DigestRequest) -> DigestReply:
    store, project = call.rack.store, call.project.id
    slots, now = DigestSlots(store), int(store.clock())
    day, limit = local_day(now), slots.limit()
    if limit:
        view = store.read_as_of(project)
        waiting = slots.without_receipt(project, worth_reading(view, now))
        chosen: list[Worth] = []
        for (
            worth
        ) in waiting:  # whether its run is still the project's is a look at the runs, so only for those that can have a slot
            if len({each.leading.outcome for each in chosen}) == limit:
                break
            if _is_here(call, view, worth):
                chosen.append(worth)
        call.check_on()
        slots.allocate_slots(project, day, now, chosen)
    return _today(call, day)


def _today(call: MapCall, day: str) -> DigestReply:
    """What has a slot of the day and still is what it was given one for. What is not is left out, and its slot stays taken."""
    store = call.rack.store
    limit, shown = DigestSlots(store).shown(call.project.id, day)
    view = store.read_as_of(call.project.id)  # after the receipts, so it has whatever they name
    worth = {each.card["id"]: each for each in worth_of(view, list(dict.fromkeys(each.card for each in shown)))}
    entries: list[DigestEntry] = []
    for receipt in shown:
        now = worth.get(receipt.card)
        if now is None or now.leading.outcome != receipt.outcome or not _is_here(call, view, now):
            continue
        why: WorthReason = {"kind": now.leading.kind, "text": now.leading.text, "ref": now.leading.ref}
        entries.append({"card": now.card, "why": why, "shown_at": receipt.at, "seen_at": receipt.seen_at})
    call.check_on()
    return {"project": view.project, "rev": view.rev, "day": day, "limit": limit, "entries": entries}


def _is_here(call: MapCall, view: MapView, worth: Worth) -> bool:
    return still_open(view, call.rack.index, worth.card["id"])


def _mark_seen(call: MapCall, asked: SeenRequest) -> SeenReply:
    """Of the card as it was in the view that it was opened from: what came of it since was not seen."""
    store, ref = call.rack.store, asked["card"]
    view = store.read_as_of(call.project.id, rev=asked["rev"])
    card = cast("wire.Result | None", view.items([ref]).get(ref))
    if card is None or "card" not in card or not still_open(view, call.rack.index, ref):
        raise MapRefused("unknown_ref", NO_REF)
    found = worth_of(view, [ref])
    if not found:
        return {"ok": True, "card": ref, "seen_at": None, "replayed": False}
    seen_at, replayed = DigestSlots(store).mark_seen(call.project.id, found[0], int(store.clock()))
    return {"ok": True, "card": ref, "seen_at": seen_at, "replayed": replayed}


def _digest_limit(call: MapCall, asked: LimitRequest) -> LimitReply:
    DigestSlots(call.rack.store).set_limit(asked["limit"])
    return {"ok": True, "limit": asked["limit"]}


def _for_no_session(answer: Callable[[MapCall, Any], object]) -> Callable[[MapCall, Any], object]:
    def answered(call: MapCall, asked: Any) -> object:
        if call.caller.pane:  # a session's, whatever else it carries: owned by visibility.py, see the note there
            raise MapRefused("not_operator", NOT_A_SESSION)
        return answer(call, asked)

    return answered


_ANSWERS: Mapping[str, tuple[Callable[[MapCall, Any], object], Callable[[object], object]]] = MappingProxyType(
    {
        "digest": (_digest, check_digest_reply),
        "allocate_slots": (_allocate_slots, check_digest_reply),
        "mark_seen": (_mark_seen, check_seen_reply),
        "digest_limit": (_digest_limit, check_limit_reply),
    }
)
OPS: Mapping[str, Op] = MappingProxyType(
    {
        name: Op(MAP_DIGEST_OPS[name], check_digest_request, _for_no_session(answer), check, scoped=name != "digest_limit")
        for name, (answer, check) in _ANSWERS.items()
    }
)
