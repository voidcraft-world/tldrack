"""The texts that only an earlier version of a thing has, for the operator to choose one of them to erase.

Somebody writes private words, edits them away and wants them gone later. The page has the newest version only, and an erase (`erase.py`)
takes the address of any version. This read gives those addresses. THE WIRE is `schemas/src/map-older.ts`, and this is its Python twin.

WHAT IS OLDER. A text that some version has and the newest does not, in any field of the thing. It is there once, at the newest version that has it,
for an erase of it takes every version. Two texts of the same words and marks are one text (`erased.py`). What is erased is left out, and so is a
quote whose report is gone: a preview cannot read that either.

THE NEWEST VERSION of a record, a source, a link and a goal is the last that was said of it. Of a case it is the last reading of each record
against it, for all of those count. A feature that the newest list has no more, and an approval that was taken back, say nothing now.

WHAT A GOAL HAS NO MORE belongs to it: each case and exclusion of an earlier version, and the readings of a case that no goal has now. Nothing
else on the page leads to those.

THE OPERATOR'S ALONE, like the erase. An id that the project does not have has no versions, and whether another project has it is not said. Only
the answer has a word. The request names things, and no refusal and no log has more than that.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from types import MappingProxyType
from typing import Any, NamedTuple, TypedDict, cast

from tldrack.project_map import erase_routes, proposals, wire
from tldrack.project_map.coverage import KIND as READINGS
from tldrack.project_map.erase import text_in
from tldrack.project_map.erased import _tokens, is_erased
from tldrack.project_map.features import versions_of
from tldrack.project_map.goals import roadmap_of
from tldrack.project_map.ops import MapCall, Op, for_no_session
from tldrack.project_map.store import MapView

MAP_OLDER_OPS: Mapping[str, str] = MappingProxyType({"older_texts": "operator"})
#: Things of one request, and texts of one reply. `more` counts the rest of the texts.
MAP_OLDER_REFS_MAX = 1000
MAP_OLDER_TEXTS_MAX = 200


class Request(TypedDict):
    op: str
    project: str
    refs: list[str]


class OlderText(TypedDict):
    """One text, as a preview takes its address: `rev` is a version of the features when `ref` is a feature."""

    ref: str
    part: str | None
    rev: int
    at: int
    field: str
    text: str


class Reply(TypedDict):
    project: wire.ProjectRef
    read_at: int
    texts: list[OlderText]
    more: int


class Version(NamedTuple):
    """What a thing said at a revision, with each part of it. `now`: that is still what it says."""

    ref: str
    rev: int
    at: int
    now: bool
    said: Sequence[tuple[str | None, Mapping[str, Any]]]


def older_texts(call: MapCall, refs: Iterable[str]) -> list[OlderText]:
    """The older texts of these things, the newest first (module note)."""
    found: list[OlderText] = []
    of: dict[str, list[Version]] = {}
    for version in _versions(call, call.rack.store.read_as_of(call.project.id), frozenset(refs)):
        of.setdefault(version.ref, []).append(version)
    for versions in of.values():
        seen = {_words(each["text"]) for version in versions if version.now for each in _texts(version)}
        for version in versions:
            for each in _texts(version):
                words = _words(each["text"])
                if words not in seen:
                    seen.add(words)
                    found.append(each)
    return sorted(found, key=lambda each: -each["at"])


def _words(text: str) -> tuple[str, ...]:
    return tuple(_tokens(text))


def _texts(version: Version) -> Iterator[OlderText]:
    for part, said in version.said:
        for field in erase_routes.MAP_ERASE_FIELDS:
            text = text_in(said, field)
            if text is not None and _tokens(text) and not is_erased(text):
                yield {"ref": version.ref, "part": part, "rev": version.rev, "at": version.at, "field": field, "text": text}


def _parts(kind: str, parts: Iterable[Mapping[str, Any]]) -> list[tuple[str | None, Mapping[str, Any]]]:
    return [(f"{kind}-{place}", each) for place, each in enumerate(parts)]


# ── The versions of each kind of thing, the newest first ──────────────────────────────────────────────────────────


def _versions(call: MapCall, view: MapView, refs: frozenset[str]) -> Iterator[Version]:
    kinds: dict[str, set[str]] = {}
    for ref in refs:
        kinds.setdefault(ref.partition("-")[0], set()).add(ref)
    features, goals, cases, approved = (kinds.pop(kind, set()) for kind in ("feature", "goal", "case", "proposal"))
    if features:
        yield from _of_features(call, features)
    if goals:
        yield from _of_goals(view, goals)
    if goals or cases:
        yield from _of_cases(view, goals, cases)
    if approved:
        yield from _of_approvals(view, approved)
    said: set[str] = set()
    for rev, at, item in view.versions({ref for held in kinds.values() for ref in held}):
        yield Version(item["id"], rev, at, item["id"] not in said, [(None, item)])
        said.add(item["id"])


def _of_features(call: MapCall, refs: set[str]) -> Iterator[Version]:
    for place, rules in enumerate(versions_of(call.rack.store, call.project.id)):
        for feature in rules.features:
            if feature["id"] in refs:
                yield Version(feature["id"], rules.version, rules.at or 0, place == 0, [(None, feature)])


def _of_goals(view: MapView, refs: set[str]) -> Iterator[Version]:
    said: set[str] = set()
    for goal in reversed(roadmap_of(view.own("goals")).versions):
        if goal["id"] in refs:
            parts = [*((case["id"], case) for case in goal["cases"]), *_parts("exclusion", goal["exclusions"])]
            yield Version(goal["id"], goal["rev"], goal["at"], goal["id"] not in said, [(None, goal), *parts])
            said.add(goal["id"])


def _of_cases(view: MapView, goals: set[str], refs: set[str]) -> Iterator[Version]:
    roadmap = roadmap_of(view.own("goals"))
    held = {case["id"] for goal in roadmap.goals.values() for case in goal["cases"]}
    lost = {case["id"] for goal in roadmap.versions if goal["id"] in goals for case in goal["cases"]} - held
    said: set[tuple[str, str]] = set()
    for change in reversed(view.own(READINGS)):
        case, of = change.said["case"], (change.said["case"], change.said["ref"])
        if case in refs or case in lost:
            yield Version(case, change.rev, change.at, case not in lost and of not in said, [(None, change.said)])
            said.add(of)


def _of_approvals(view: MapView, refs: set[str]) -> Iterator[Version]:
    said: set[str] = set()
    for change in reversed(view.own(proposals.KIND)):
        ref, says = change.said["proposal"], change.said["says"]
        if ref in refs:
            if says is not None:
                parts = _parts("outcome", says["outcomes"])
                yield Version(ref, change.rev, change.at, ref not in said, [(None, says), *parts])
            said.add(ref)


# ── The op ────────────────────────────────────────────────────────────────────────────────────────────────────────


def check_request(value: object) -> Request:
    asked = wire._fields("request", value, Request)
    wire._one_of("request.op", asked["op"], tuple(MAP_OLDER_OPS))
    wire._match("request.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    for at, ref in wire._items("request.refs", asked["refs"], least=1, most=MAP_OLDER_REFS_MAX):
        wire._match(at, ref, erase_routes.MAP_ERASE_REF_RE)
    wire._distinct("request.refs", asked["refs"])
    return cast(Request, asked)


def check_reply(value: object) -> Reply:
    reply = wire._fields("reply", value, Reply)
    wire.check_project(reply["project"], "reply.project")
    wire._count("reply.read_at", reply["read_at"])
    for at, row in wire._items("reply.texts", reply["texts"], most=MAP_OLDER_TEXTS_MAX):
        text = wire._fields(at, row, OlderText)
        wire._match(f"{at}.ref", text["ref"], erase_routes.MAP_ERASE_REF_RE)
        wire._maybe(f"{at}.part", text["part"], lambda where, part: wire._match(where, part, erase_routes.MAP_ERASE_PART_RE))
        wire._rev(f"{at}.rev", text["rev"])
        wire._count(f"{at}.at", text["at"])
        wire._one_of(f"{at}.field", text["field"], erase_routes.MAP_ERASE_FIELDS)
        wire._text(f"{at}.text", text["text"], proposals.MAP_PROPOSAL_TEXT_MAX)
    wire._count("reply.more", reply["more"])
    return cast(Reply, reply)


def _answer(call: MapCall, asked: Request) -> Reply:
    texts = older_texts(call, asked["refs"])
    call.check_on()
    return {
        "project": call.project.wire(),
        "read_at": int(call.rack.store.clock()),
        "texts": texts[:MAP_OLDER_TEXTS_MAX],
        "more": max(0, len(texts) - MAP_OLDER_TEXTS_MAX),
    }


OPS: Mapping[str, Op] = MappingProxyType(
    {
        "older_texts": Op(
            MAP_OLDER_OPS["older_texts"], check_request, for_no_session(_answer, erase_routes.NOT_A_SESSION), check_reply
        )
    }
)
