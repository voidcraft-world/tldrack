"""Erasing a text of the map for good: the ops, what answers them, and the checks of both.

THE WIRE is `schemas/src/map-erase.ts`, which owns every shape and what a page has to show before the press: see the notes there. This is its
Python twin. `schemas/tests/twins.test.ts` pins the constants and the fields, and both replay `schemas/tests/fixtures/map-erase.json`. What
is found, what is erased and what stays: owned by `erase.py`, see the note there.

THE OPERATOR'S ALONE. Each op needs the decision secret, and one that names a pane is a session's, whatever else it carries. So no session
erases anything, and none learns where the words are.

NO WORD GOES ANYWHERE ELSE. Only a preview has the text, once. The request that erases names it by where it stands, and the receipt, every
refusal and the log have none of it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from itertools import islice
from types import MappingProxyType
from typing import Any, TypedDict, cast

from tldrack.findings import FINDING_SUBMISSION_ID_RE
from tldrack.project_map import erase, wire
from tldrack.project_map.erase import MAP_ERASE_LEFT, MAP_ERASE_PLACES_MAX, MAP_ERASE_THINGS_MAX, Chosen, Left, Place, Thing
from tldrack.project_map.erased import is_erased
from tldrack.project_map.ops import MapCall, Op, for_no_session
from tldrack.project_map.proposals import MAP_PROPOSAL_TEXT_MAX, _digest
from tldrack.wire_checks import Checks

MAP_ERASE_OPS: Mapping[str, str] = MappingProxyType({"preview_erase": "operator", "erase_text": "operator"})
#: What has a text that can be erased. A case stands for what the operator read against it.
MAP_ERASE_REF_RE = re.compile(r"(?:src-[0-9a-f]{16}|(?:result|decision|idea|edge|goal|case|proposal|feature)-[0-9a-f]{12})")
MAP_ERASE_PART_RE = re.compile(r"(?:case-[0-9a-f]{12}|(?:exclusion|outcome)-[0-9]{1,2})")
#: Every field that can have words of somebody. Which of them a thing has is its own to say.
MAP_ERASE_FIELDS = (
    "title",
    "reason",
    "answer",
    "detail",
    "test",
    "owner",
    "revisit",
    "outcome",
    "limits",
    "conditions",
    "how",
    "decision",
    "changes",
    "unless",
    "intent",
    "question",
    "check",
    "stop",
    "text",
    "name",
)
#: Whether the old bytes are out of the file. `owed`: something else was using it, and the next start or erase does it.
MAP_ERASE_FILE = ("clean", "owed")
NOT_A_SESSION = "only the operator erases what the map has: no session does, and none is told where it is"

_CHECKS = Checks(wire.MapInvalid)
_match, _one_of, _fields, _items, _whole = _CHECKS.match, _CHECKS.one_of, _CHECKS.fields, _CHECKS.items, _CHECKS.whole


class PreviewRequest(TypedDict):
    op: str
    project: str
    ref: str
    part: str | None
    rev: int | None
    field: str


class EraseRequest(TypedDict):
    op: str
    press: str
    project: str
    ref: str
    part: str | None
    rev: int | None
    field: str
    key: str
    others: list[str] | None


class PreviewReply(TypedDict):
    project: wire.ProjectRef
    read_at: int
    text: str
    everywhere: bool
    things: list[Thing]
    unlisted: int
    places: list[Place]
    more: int
    left: list[Left]
    key: str


class Receipt(TypedDict):
    ok: bool
    project: str
    at: int
    marker: str
    places: int
    everywhere: bool
    file: str
    replayed: bool


class StaleErase(TypedDict):
    """What `stale_rev` comes with. `places`: how many there are now, and null when it kept changing."""

    kind: str
    places: int | None


# ── The checks ────────────────────────────────────────────────────────────────────────────────────────────────────


def check_erase_request(value: object) -> Mapping[str, Any]:
    at = "request"
    said = _CHECKS.mapping(at, value)
    op = _one_of(f"{at}.op", said.get("op"), tuple(MAP_ERASE_OPS))
    asked = _fields(at, said, PreviewRequest if op == "preview_erase" else EraseRequest)
    _match(f"{at}.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    _match(f"{at}.ref", asked["ref"], MAP_ERASE_REF_RE)
    wire._maybe(f"{at}.part", asked["part"], lambda where, part: _match(where, part, MAP_ERASE_PART_RE))
    wire._maybe(f"{at}.rev", asked["rev"], wire._rev)
    _one_of(f"{at}.field", asked["field"], MAP_ERASE_FIELDS)
    if op == "erase_text":
        _match(f"{at}.press", asked["press"], FINDING_SUBMISSION_ID_RE)
        _match(f"{at}.key", asked["key"], wire.MAP_DIGEST_RE)
        if asked["others"] is not None:
            for where, ref in _items(f"{at}.others", asked["others"], least=0, most=MAP_ERASE_THINGS_MAX):
                _match(where, ref, MAP_ERASE_REF_RE)
            _CHECKS.distinct(f"{at}.others", asked["others"])
    return asked


def check_preview_reply(value: object) -> PreviewReply:
    reply = _fields("reply", value, PreviewReply)
    wire.check_project(reply["project"], "reply.project")
    wire._count("reply.read_at", reply["read_at"])
    wire._text("reply.text", reply["text"], MAP_PROPOSAL_TEXT_MAX)
    _CHECKS.boolean("reply.everywhere", reply["everywhere"])
    for at, row in _items("reply.things", reply["things"], least=1, most=2 * MAP_ERASE_THINGS_MAX):
        thing = _fields(at, row, Thing)
        _match(f"{at}.ref", thing["ref"], MAP_ERASE_REF_RE)
        wire._maybe(f"{at}.title", thing["title"], lambda where, title: wire._line(where, title, wire.MAP_LINE_MAX))
        _CHECKS.boolean(f"{at}.own", thing["own"])
        _CHECKS.boolean(f"{at}.whole", thing["whole"])
        _whole(f"{at}.places", thing["places"], 1, wire.MAP_REV_MAX)
    _CHECKS.distinct("reply.things", [row["ref"] for row in reply["things"]])
    wire._count("reply.unlisted", reply["unlisted"])
    for at, row in _items("reply.places", reply["places"], least=1, most=MAP_ERASE_PLACES_MAX):
        place = _fields(at, row, Place)
        _match(f"{at}.ref", place["ref"], MAP_ERASE_REF_RE)
        wire._rev(f"{at}.rev", place["rev"])
        wire._count(f"{at}.at", place["at"])
        _one_of(f"{at}.field", place["field"], MAP_ERASE_FIELDS)
        _CHECKS.boolean(f"{at}.features", place["features"])
    wire._count("reply.more", reply["more"])
    for at, row in _items("reply.left", reply["left"], least=len(MAP_ERASE_LEFT), most=len(MAP_ERASE_LEFT)):
        left = _fields(at, row, Left)
        _one_of(f"{at}.place", left["place"], MAP_ERASE_LEFT)
        wire._maybe(f"{at}.has", left["has"], _CHECKS.boolean)
    _CHECKS.distinct("reply.left", [row["place"] for row in reply["left"]])
    _match("reply.key", reply["key"], wire.MAP_DIGEST_RE)
    return cast(PreviewReply, reply)


def check_receipt(value: object) -> Receipt:
    reply = _fields("reply", value, Receipt)
    if reply["ok"] is not True:
        raise wire.MapInvalid("reply.ok", "is true")
    _match("reply.project", reply["project"], wire.MAP_PROJECT_ID_RE)
    wire._count("reply.at", reply["at"])
    wire._line("reply.marker", reply["marker"], wire.MAP_LINE_MAX)
    if not is_erased(reply["marker"]):
        raise wire.MapInvalid("reply.marker", "is what stands where the words were")
    _whole("reply.places", reply["places"], 1, wire.MAP_REV_MAX)
    _CHECKS.boolean("reply.everywhere", reply["everywhere"])
    _one_of("reply.file", reply["file"], MAP_ERASE_FILE)
    _CHECKS.boolean("reply.replayed", reply["replayed"])
    return cast(Receipt, reply)


def check_erase_refusal(value: object) -> wire.ErrorReply:
    return wire.check_part_refusal(
        value, erase.KIND, StaleErase, lambda at, said: wire._maybe(f"{at}.places", said["places"], wire._count)
    )


# ── What answers them ─────────────────────────────────────────────────────────────────────────────────────────────


def _chosen(asked: Mapping[str, Any]) -> Chosen:
    return {"ref": asked["ref"], "part": asked["part"], "rev": asked["rev"], "field": asked["field"]}


def _preview(call: MapCall, asked: PreviewRequest) -> PreviewReply:
    found = erase.preview(call, _chosen(asked))
    places = list(islice(found.places, MAP_ERASE_PLACES_MAX))
    listed, left = erase.things(call, found), erase.left_by(call, found.erasure)
    call.check_on()
    return {
        "project": call.project.wire(),
        "read_at": int(call.rack.store.clock()),
        "text": found.text,
        "everywhere": found.taking(None).everywhere,
        "things": listed,
        "unlisted": len(found.counts) - len(listed),
        "places": places,
        "more": sum(1 for _ in found.places) - len(places),
        "left": left,
        "key": found.key,
    }


def _erase(call: MapCall, asked: EraseRequest) -> Receipt:
    named = {"key": asked["key"], "press": asked["press"], "asked": _digest(sorted(asked.items()))}
    made = erase.erase_text(call, _chosen(asked), asked["others"], **named)
    return {
        "ok": True,
        "project": call.project.id,
        "at": made.at,
        "marker": made.marker,
        "places": made.places,
        "everywhere": made.everywhere,
        "file": "clean" if call.rack.store.clean_erased() else "owed",
        "replayed": made.replayed,
    }


OPS: Mapping[str, Op] = MappingProxyType(
    {
        "preview_erase": Op(
            MAP_ERASE_OPS["preview_erase"], check_erase_request, for_no_session(_preview, NOT_A_SESSION), check_preview_reply
        ),
        "erase_text": Op(MAP_ERASE_OPS["erase_text"], check_erase_request, for_no_session(_erase, NOT_A_SESSION), check_receipt),
    }
)
