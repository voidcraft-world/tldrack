"""How far and how wide the work of a project went: the ops, what answers them, and the checks of both.

THE WIRE is `schemas/src/map-direction.ts`, which owns every shape and what a page may send: see the notes there. This is its Python
twin. `schemas/tests/twins.test.ts` pins the constants and the fields, and both replay `schemas/tests/fixtures/map-direction.json`.
What an entry is, when it counts and where it belongs: owned by `direction.py`, see the note there.

THE OPERATOR'S ALONE. What is counted has findings, reviews and the fixes of lessons in it, so a total is as private as they are
(`visibility.py`). No session's pane is answered, whatever else it carries.

A CHECK OF A REPLY COUNTS AGAIN. Every number of what counts and every cell is worked out of the entries beside it, in both languages, so
that none leaves which the records behind it do not add up to. What does not count is not beside it, and is held to what it can be.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from types import MappingProxyType
from typing import Any, TypedDict, cast

from tldrack.findings import is_link
from tldrack.project_map import wire
from tldrack.project_map.access import NO_REF
from tldrack.project_map.direction import (
    DAY_SECONDS,
    MAP_BREADTH_KINDS,
    MAP_DEPTH_KINDS,
    MAP_DIRECTION_EXCEPTIONS,
    MAP_ENTRY_KINDS,
    MAP_EVIDENCE_KINDS,
    MAP_PLACED_BY,
    MAP_TOUCHES,
    MAP_UNPLACED,
    MAP_WINDOWS,
    MAP_WORK,
    Body,
    Entry,
    Evidence,
    Mapped,
    Windows,
    body_of,
    evidence_of,
    feature_history,
    paths_of,
    project_direction,
    remapping,
)
from tldrack.project_map.feature_routes import MAP_FEATURE_ID_RE
from tldrack.project_map.features import MAP_FEATURES_MAX, branches_of, rules_of, slots_of, tree_fault, version_at
from tldrack.project_map.history_sources import HistoryRecord
from tldrack.project_map.ops import MapCall, Op, for_no_session
from tldrack.project_map.store import MapRefused, MapView
from tldrack.wire_checks import Checks, NotRequired

MAP_DIRECTION_DAYS_DEFAULT = 14
MAP_DIRECTION_DAYS_MAX = 366
#: Records and paths that one entry shows. It says how many it has.
MAP_ENTRY_RECORDS_MAX = 20
MAP_ENTRY_PATHS_MAX = 20
MAP_ENTRY_QUESTIONS_MAX = 100
MAP_ENTRY_ID_RE = re.compile(r"entry-[0-9a-f]{12}")
MAP_EVIDENCE_ID_RE = re.compile(r"[A-Za-z]+-[0-9A-Za-z-]{1,64}")
MAP_LOCATOR_NAME_RE = re.compile(r"[a-z]{1,20}")
MAP_ENTRY_WINDOWS = (*MAP_WINDOWS, "earlier")
MAP_EVIDENCE_STANDINGS = ("current", "stale", "unknown")
MAP_DIRECTION_OPS: Mapping[str, str] = MappingProxyType({"project_direction": "operator", "feature_history": "operator"})
NOT_A_SESSION = "where a project went is the operator's to read: it counts what no session is shown"
TOO_MANY = f"these windows have more than {wire.MAP_REPLY_MAX} entries: ask for fewer days"


class DirectionRequest(TypedDict):
    op: str
    project: str
    days: int
    cutoff: NotRequired[int]
    version: NotRequired[int]
    against: NotRequired[int]


class FeatureHistoryRequest(TypedDict):
    op: str
    project: str
    feature: str | None
    days: int
    limit: int
    cutoff: NotRequired[int]
    version: NotRequired[int]
    after: NotRequired[str]


class Window(TypedDict):
    after: int
    through: int


class BothWindows(TypedDict):
    current: Window
    prior: Window


class UnprovenOnly(TypedDict):
    current: int | None
    prior: int | None


class Breadth(TypedDict):
    current: int
    prior: int
    of: int
    unproven_only: UnprovenOnly


class Counts(TypedDict):
    changes: int
    decisions: int
    experiments: int
    verifications: int
    further: int


class Totals(TypedDict):
    current: Counts
    prior: Counts


class BranchCell(Counts):
    work: str
    unproven_merges: int | None


class Cell(BranchCell):
    entries: list[str]


class Cells(TypedDict):
    current: Cell
    prior: Cell
    exceptions: int
    partial: bool


class BranchCells(TypedDict):
    current: BranchCell
    prior: BranchCell
    exceptions: int
    partial: bool


class DirectionFeature(TypedDict):
    id: str
    slot: int
    name: str
    parent: str | None
    mapped: bool
    touch: str | None
    first_at: int | None
    last_at: int | None
    current: Cell
    prior: Cell
    exceptions: int
    partial: bool
    own_and_below: BranchCells


class Member(TypedDict):
    feature: str
    by: str


class Asked(TypedDict):
    ref: str
    place: int | None


class Cited(TypedDict):
    ref: str
    kind: str
    locator: dict[str, str | int]
    title: str
    state: str
    at: int | None
    standing: str
    coverage: wire.Coverage
    proof: bool
    link: str | None


class DirectionEntry(TypedDict):
    id: str
    kind: str
    title: str
    state: str
    at: int | None
    window: str | None
    exception: str | None
    features: list[Member]
    unplaced: str | None
    questions: list[Asked]
    paths: list[str]
    path_count: int
    records: list[Cited]
    record_count: int


class NamedQuestion(TypedDict):
    ref: str
    kind: str
    title: str


class Exceptions(TypedDict):
    reason: str
    entries: int


class GroupFeature(TypedDict):
    feature: str
    entries: int


class Group(TypedDict):
    path: str | None
    entries: int
    features: list[GroupFeature]
    unassigned: int


class OldFeature(TypedDict):
    id: str
    slot: int
    name: str


class Moved(TypedDict):
    entry: str
    before: list[str]
    after: list[str]


class Remapping(TypedDict):
    version: int
    accepted_at: int
    features: list[OldFeature]
    breadth: Breadth
    moved: list[Moved]


class EvidenceArea(TypedDict):
    kind: str
    state: str
    reason: str | None


class DirectionReply(TypedDict):
    project: wire.ProjectRef
    rev: int
    read_at: int
    cutoff: int
    days: int
    windows: BothWindows
    version: int
    latest: int
    breadth: Breadth
    totals: Totals
    features: list[DirectionFeature]
    unassigned: Cells
    entries: list[DirectionEntry]
    questions: list[NamedQuestion]
    exceptions: list[Exceptions]
    later: int
    groups: list[Group]
    remapping: Remapping | None
    partial: bool
    coverage: list[EvidenceArea]


class FeatureHistoryReply(TypedDict):
    project: wire.ProjectRef
    rev: int
    read_at: int
    cutoff: int
    days: int
    windows: BothWindows
    version: int
    feature: OldFeature | None
    total: int
    counted: int
    entries: list[DirectionEntry]
    questions: list[NamedQuestion]
    next_after: str | None
    partial: bool
    coverage: list[EvidenceArea]


_CHECKS = Checks(wire.MapInvalid)
_fields, _items, _match, _whole, _one_of = _CHECKS.fields, _CHECKS.items, _CHECKS.match, _CHECKS.whole, _CHECKS.one_of
_count, _rev, _maybe = wire._count, wire._rev, wire._maybe


# ── A request ─────────────────────────────────────────────────────────────────────────────────────────────────────


def check_direction_request(value: object) -> Mapping[str, Any]:
    at = "request"
    said = _CHECKS.mapping(at, value)
    op = _one_of(f"{at}.op", said.get("op"), tuple(MAP_DIRECTION_OPS))
    filled = {"days": MAP_DIRECTION_DAYS_DEFAULT, **said}
    if op == "project_direction":
        asked = _fields(at, filled, DirectionRequest, optional=("cutoff", "version", "against"))
    else:
        filled = {"limit": wire.MAP_PAGE_DEFAULT, **filled}
        asked = _fields(at, filled, FeatureHistoryRequest, optional=("cutoff", "version", "after"))
    _match(f"{at}.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    if op == "feature_history":
        _maybe(f"{at}.feature", asked["feature"], _feature)
        _whole(f"{at}.limit", asked["limit"], 1, wire.MAP_PAGE_MAX)
    _whole(f"{at}.days", asked["days"], 1, MAP_DIRECTION_DAYS_MAX)
    for name, check in (("cutoff", _count), ("version", _count), ("against", _rev), ("after", _entry_id)):
        if name in asked:
            check(f"{at}.{name}", asked[name])
    if "cutoff" in asked:
        _reaches(f"{at}.cutoff", asked)
    if "after" in asked and not ("cutoff" in asked and "version" in asked):
        raise wire.MapInvalid(f"{at}.after", "is of the cutoff and the version of the first page")
    return asked


def _reaches(at: str, said: Mapping[str, Any]) -> None:
    if said["cutoff"] < 2 * said["days"] * DAY_SECONDS:
        raise wire.MapInvalid(at, "has both windows before it")


def _feature(at: str, value: object) -> None:
    _match(at, value, MAP_FEATURE_ID_RE)


def _entry_id(at: str, value: object) -> None:
    _match(at, value, MAP_ENTRY_ID_RE)


# ── The parts of a reply ──────────────────────────────────────────────────────────────────────────────────────────


def _about(reply: Mapping[str, Any]) -> None:
    """What both replies open with."""
    wire.check_project(reply["project"], "reply.project")
    for name in ("rev", "read_at", "cutoff"):
        _count(f"reply.{name}", reply[name])
    _whole("reply.days", reply["days"], 1, MAP_DIRECTION_DAYS_MAX)
    _reaches("reply.cutoff", reply)
    if reply["cutoff"] > reply["read_at"]:
        raise wire.MapInvalid("reply.cutoff", "is not after the read")
    windows = _fields("reply.windows", reply["windows"], BothWindows)
    for name, window in _windows(Windows(reply["cutoff"], reply["days"])).items():
        _fields(f"reply.windows.{name}", windows[name], Window)
        if windows[name] != window:
            raise wire.MapInvalid(f"reply.windows.{name}", "is as long as the other, and ends where that starts or at the cutoff")
    _count("reply.version", reply["version"])
    _CHECKS.boolean("reply.partial", reply["partial"])
    areas = _items("reply.coverage", reply["coverage"], most=len(MAP_EVIDENCE_KINDS))
    for at, area in areas:
        _one_of(f"{at}.kind", _fields(at, area, EvidenceArea)["kind"], MAP_EVIDENCE_KINDS)
        wire._explained(at, area)
    if [area["kind"] for _at, area in areas] != list(MAP_EVIDENCE_KINDS):
        raise wire.MapInvalid("reply.coverage", "has each kind once, in their order")


def _old_feature(at: str, value: object, shape: type = OldFeature) -> Mapping[str, Any]:
    feature = _fields(at, value, shape)
    _feature(f"{at}.id", feature["id"])
    _rev(f"{at}.slot", feature["slot"])
    wire._line(f"{at}.name", feature["name"], wire.MAP_LINE_MAX)
    return feature


def _breadth(at: str, value: object) -> Mapping[str, Any]:
    breadth = _fields(at, value, Breadth)
    for name in ("current", "prior", "of"):
        _count(f"{at}.{name}", breadth[name])
    for window, number in _fields(f"{at}.unproven_only", breadth["unproven_only"], UnprovenOnly).items():
        _maybe(f"{at}.unproven_only.{window}", number, _count)
    return breadth


def _entries(reply: Mapping[str, Any], *, most: int) -> list[Mapping[str, Any]]:
    """The entries with the questions beside them."""
    windows = Windows(reply["cutoff"], reply["days"])
    entries = [_entry(at, each, windows) for at, each in _items("reply.entries", reply["entries"], most=most)]
    named = []
    for at, each in _items("reply.questions", reply["questions"], most=wire.MAP_REPLY_MAX * MAP_ENTRY_QUESTIONS_MAX):
        question = _fields(at, each, NamedQuestion)
        _match(f"{at}.ref", question["ref"], MAP_EVIDENCE_ID_RE)
        _one_of(f"{at}.kind", question["kind"], MAP_EVIDENCE_KINDS)
        wire._line(f"{at}.title", question["title"], wire.MAP_LINE_MAX)
        named.append(question["ref"])
    _CHECKS.distinct("reply.entries", [entry["id"] for entry in entries])
    _CHECKS.distinct("reply.questions", named)
    if set(named) != {asked["ref"] for entry in entries for asked in entry["questions"]}:
        raise wire.MapInvalid("reply.questions", "are those of the entries")
    return entries


def _entry(at: str, value: object, windows: Windows) -> Mapping[str, Any]:
    entry = _fields(at, value, DirectionEntry)
    _entry_id(f"{at}.id", entry["id"])
    _one_of(f"{at}.kind", entry["kind"], MAP_ENTRY_KINDS)
    for name in ("title", "state"):
        wire._line(f"{at}.{name}", entry[name], wire.MAP_LINE_MAX)
    _maybe(f"{at}.at", entry["at"], _count)
    _maybe(f"{at}.window", entry["window"], lambda where, said: _one_of(where, said, MAP_ENTRY_WINDOWS))
    _maybe(f"{at}.exception", entry["exception"], lambda where, said: _one_of(where, said, MAP_DIRECTION_EXCEPTIONS))
    for where, each in _items(f"{at}.features", entry["features"], most=MAP_FEATURES_MAX):
        member = _fields(where, each, Member)
        _feature(f"{where}.feature", member["feature"])
        _one_of(f"{where}.by", member["by"], MAP_PLACED_BY)
    _maybe(f"{at}.unplaced", entry["unplaced"], lambda where, said: _one_of(where, said, MAP_UNPLACED))
    for where, each in _items(f"{at}.questions", entry["questions"], least=1, most=MAP_ENTRY_QUESTIONS_MAX):
        asked = _fields(where, each, Asked)
        _match(f"{where}.ref", asked["ref"], MAP_EVIDENCE_ID_RE)
        _maybe(f"{where}.place", asked["place"], _rev)
    for where, path in _items(f"{at}.paths", entry["paths"], most=MAP_ENTRY_PATHS_MAX):
        wire._path(where, path)
    _count(f"{at}.path_count", entry["path_count"])
    for where, each in _items(f"{at}.records", entry["records"], least=1, most=MAP_ENTRY_RECORDS_MAX):
        _cited(where, each)
    _count(f"{at}.record_count", entry["record_count"])
    _CHECKS.distinct(f"{at}.features", [member["feature"] for member in entry["features"]])
    _CHECKS.distinct(f"{at}.questions", [asked["ref"] for asked in entry["questions"]])
    if entry["at"] is not None and entry["at"] > windows.cutoff:
        raise wire.MapInvalid(f"{at}.at", "is not after the cutoff")
    if entry["window"] != windows.of(entry["at"]):
        raise wire.MapInvalid(f"{at}.window", "is the one that its time is in")
    if entry["exception"] is None and (entry["at"] is None or entry["kind"] == "activity"):
        raise wire.MapInvalid(f"{at}.exception", "is there for what has no time, and for what is no work")
    if (entry["unplaced"] is None) != bool(entry["features"]):
        raise wire.MapInvalid(f"{at}.unplaced", "says why it is in no feature")
    if any((asked["place"] is None) != (entry["exception"] is not None) for asked in entry["questions"]):
        raise wire.MapInvalid(f"{at}.questions", "give a place to each entry that counts")
    for name, shown, most in (("path", "paths", MAP_ENTRY_PATHS_MAX), ("record", "records", MAP_ENTRY_RECORDS_MAX)):
        if len(entry[shown]) != min(entry[f"{name}_count"], most):
            raise wire.MapInvalid(f"{at}.{name}_count", "counts all of them")
    return entry


def _cited(at: str, value: object) -> None:
    row = _fields(at, value, Cited)
    _match(f"{at}.ref", row["ref"], MAP_EVIDENCE_ID_RE)
    _one_of(f"{at}.kind", row["kind"], MAP_EVIDENCE_KINDS)
    for name, said in _CHECKS.mapping(f"{at}.locator", row["locator"]).items():
        _match(f"{at}.locator", name, MAP_LOCATOR_NAME_RE)
        if isinstance(said, str):
            wire._line(f"{at}.locator.{name}", said, wire.MAP_LINE_MAX)
        else:
            _count(f"{at}.locator.{name}", said)
    for name in ("title", "state"):
        wire._line(f"{at}.{name}", row[name], wire.MAP_LINE_MAX)
    _maybe(f"{at}.at", row["at"], _count)
    _one_of(f"{at}.standing", row["standing"], MAP_EVIDENCE_STANDINGS)
    wire._coverage(f"{at}.coverage", row["coverage"])
    _CHECKS.boolean(f"{at}.proof", row["proof"])
    if row["link"] is not None and not is_link(row["link"]):
        raise wire.MapInvalid(f"{at}.link", "is a plain https link")


# ── The replies ───────────────────────────────────────────────────────────────────────────────────────────────────


def _counts(entries: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    """What entries come to, off the wire. `Mapped.tally` has the same of what was read."""
    held = list(entries)
    kinds = [entry["kind"] for entry in held]
    further = [e for e in held if e["kind"] in MAP_DEPTH_KINDS and any(asked["place"] > 1 for asked in e["questions"])]
    return {
        "changes": kinds.count("change"),
        "decisions": kinds.count("decision"),
        "experiments": kinds.count("experiment"),
        "verifications": kinds.count("verification"),
        "further": len(further),
    }


def _figures(at: str, row: Mapping[str, Any], work: str, shape: type) -> None:
    """One of the two figures of a feature, which says which one it is."""
    _count(f"{at}.exceptions", row["exceptions"])
    _CHECKS.boolean(f"{at}.partial", row["partial"])
    for window in MAP_WINDOWS:
        where = f"{at}.{window}"
        cell = _fields(where, row[window], shape)
        _one_of(f"{where}.work", cell["work"], (work,))
        for name in Counts.__annotations__:
            _count(f"{where}.{name}", cell[name])
        _maybe(f"{where}.unproven_merges", cell["unproven_merges"], _count)


def _comes_to(cell: Mapping[str, Any], entries: Iterable[Mapping[str, Any]]) -> bool:
    return all(cell[name] == number for name, number in _counts(entries).items())


def _check_merges(at: str, row: Mapping[str, Any]) -> None:
    if sum(row[window]["unproven_merges"] or 0 for window in MAP_WINDOWS) > row["exceptions"]:
        raise wire.MapInvalid(f"{at}.exceptions", "has the merges that nothing proves")


def _check_cells(at: str, row: Mapping[str, Any], feature: str | None, entries: Sequence[Mapping[str, Any]]) -> None:
    _figures(at, row, MAP_WORK[0], Cell)
    for window in MAP_WINDOWS:
        where, cell = f"{at}.{window}", row[window]
        for each, ref in _items(f"{where}.entries", cell["entries"], most=wire.MAP_REPLY_MAX):
            _entry_id(each, ref)
        of = [entry for entry in entries if entry["window"] == window]
        held = [e for e in of if (any(m["feature"] == feature for m in e["features"]) if feature else not e["features"])]
        if cell["entries"] != [entry["id"] for entry in held]:
            raise wire.MapInvalid(f"{where}.entries", "are the entries of this window that belong here, in their order")
        if not _comes_to(cell, held):
            raise wire.MapInvalid(where, "counts its entries")
    _check_merges(at, row)


def _check_branches(features: Sequence[Mapping[str, Any]], entries: Sequence[Mapping[str, Any]], excepted: int) -> None:
    """What counts is counted again, each entry once in a branch. Of what is not beside it, a branch has no less than the most that one part
    of it has, and no more than all of them: the own work of the feature, and the branch of each one right below."""
    fault = tree_fault(features)
    if fault is not None:
        raise wire.MapInvalid(f"reply.features.{fault[0]}.parent", fault[1])
    above = branches_of(features)
    held: dict[str, list[Mapping[str, Any]]] = {feature: [] for feature in above}
    for entry in entries:
        for branch in {branch for member in entry["features"] for branch in above[member["feature"]]}:
            held[branch].append(entry)
    for place, feature in enumerate(features):
        at, whole = f"reply.features.{place}.own_and_below", feature["own_and_below"]
        parts = [feature, *(each["own_and_below"] for each in features if each["parent"] == feature["id"])]
        for window in MAP_WINDOWS:
            if not _comes_to(whole[window], [entry for entry in held[feature["id"]] if entry["window"] == window]):
                raise wire.MapInvalid(f"{at}.{window}", "counts each entry of the branch once")
            if not _is_union(whole[window]["unproven_merges"], [part[window]["unproven_merges"] for part in parts]):
                raise wire.MapInvalid(f"{at}.{window}.unproven_merges", "are those of its parts, each once")
        if not _is_union(whole["exceptions"], [part["exceptions"] for part in parts]) or whole["exceptions"] > excepted:
            raise wire.MapInvalid(f"{at}.exceptions", "are those of its parts, each once")
        _check_merges(at, whole)
        if whole["partial"] != any(part["partial"] for part in parts):
            raise wire.MapInvalid(f"{at}.partial", "is what any part of it is")


def _is_union(number: int | None, parts: Sequence[int | None]) -> bool:
    """Whether sets of these sizes can come to one of this size. What is unknown of one is unknown of all."""
    known = [part for part in parts if part is not None]
    if number is None or len(known) < len(parts):
        return number is None and len(known) < len(parts)
    return max(known) <= number <= sum(known)


def check_direction_reply(value: object) -> DirectionReply:
    reply = _fields("reply", value, DirectionReply)
    _about(reply)
    _count("reply.latest", reply["latest"])
    if reply["version"] > reply["latest"]:
        raise wire.MapInvalid("reply.version", "is not newer than the newest")
    entries = _entries(reply, most=wire.MAP_REPLY_MAX)
    for place, entry in enumerate(entries):
        if entry["exception"] is not None or entry["window"] not in MAP_WINDOWS:
            raise wire.MapInvalid(f"reply.entries.{place}", "counts, and is in one of the windows")
        if place and (entry["at"], entry["id"]) < (entries[place - 1]["at"], entries[place - 1]["id"]):
            raise wire.MapInvalid(f"reply.entries.{place}.at", "comes after the one before it")
    features = []
    for at, each in _items("reply.features", reply["features"], most=MAP_FEATURES_MAX):
        feature = _old_feature(at, each, DirectionFeature)
        _CHECKS.boolean(f"{at}.mapped", feature["mapped"])
        _maybe(f"{at}.touch", feature["touch"], lambda where, said: _one_of(where, said, MAP_TOUCHES))
        for name in ("first_at", "last_at"):
            _maybe(f"{at}.{name}", feature[name], _count)
        _check_cells(at, feature, feature["id"], entries)
        _touch_together(at, feature)
        _maybe(f"{at}.parent", feature["parent"], _feature)
        _figures(
            f"{at}.own_and_below",
            _fields(f"{at}.own_and_below", feature["own_and_below"], BranchCells),
            MAP_WORK[1],
            BranchCell,
        )
        features.append(feature)
    _CHECKS.distinct("reply.features", [feature["id"] for feature in features])
    _check_cells("reply.unassigned", _fields("reply.unassigned", reply["unassigned"], Cells), None, entries)
    known = {feature["id"] for feature in features}
    for place, entry in enumerate(entries):
        if not known.issuperset(member["feature"] for member in entry["features"]):
            raise wire.MapInvalid(f"reply.entries.{place}.features", "are in the list")
    breadth = _breadth("reply.breadth", reply["breadth"])
    totals = _fields("reply.totals", reply["totals"], Totals)
    for window in MAP_WINDOWS:
        if breadth[window] != sum(_is_touched(feature[window]) for feature in features):
            raise wire.MapInvalid(f"reply.breadth.{window}", "counts the features with a change or a decision")
        for name, number in _fields(f"reply.totals.{window}", totals[window], Counts).items():
            _count(f"reply.totals.{window}.{name}", number)
        if totals[window] != _counts(entry for entry in entries if entry["window"] == window):
            raise wire.MapInvalid(f"reply.totals.{window}", "counts each entry once")
        bare = [f for f in features if f[window]["unproven_merges"] and not f[window]["entries"]]
        cells = [row[window]["unproven_merges"] for row in (*features, reply["unassigned"])]
        if any((number is None) != (breadth["unproven_only"][window] is None) for number in cells):
            raise wire.MapInvalid(f"reply.breadth.unproven_only.{window}", "is unknown where the merges of each feature are")
        if (breadth["unproven_only"][window] or 0) != len(bare):
            raise wire.MapInvalid(
                f"reply.breadth.unproven_only.{window}", "counts the features with such merges and nothing that counts"
            )
    if breadth["of"] != sum(feature["mapped"] for feature in features):
        raise wire.MapInvalid("reply.breadth.of", "counts the features that something can belong to")
    _exceptions(reply["exceptions"])
    _check_branches(features, entries, sum(each["entries"] for each in reply["exceptions"]))
    _count("reply.later", reply["later"])
    for at, each in _items("reply.groups", reply["groups"], most=wire.MAP_REPLY_MAX * MAP_ENTRY_PATHS_MAX):
        _group(at, each, known)
    _CHECKS.distinct("reply.groups", [group["path"] for group in reply["groups"]])
    if reply["remapping"] is not None:
        _remapping(reply["remapping"], reply, entries)
    return cast(DirectionReply, reply)


def _is_touched(cell: Mapping[str, Any]) -> bool:
    return bool(sum(cell[f"{kind}s"] for kind in MAP_BREADTH_KINDS))


def _touch_together(at: str, feature: Mapping[str, Any]) -> None:
    now, before = (_is_touched(feature[window]) for window in MAP_WINDOWS)
    if (feature["touch"] is not None) != now or (feature["touch"] == "continuing") != (now and before):
        raise wire.MapInvalid(f"{at}.touch", "is what the two windows say")
    first, last = feature["first_at"], feature["last_at"]
    if (first is None) != (last is None) or (first is not None and last is not None and first > last):
        raise wire.MapInvalid(f"{at}.last_at", "is there with the first, and not before it")


def _exceptions(value: object) -> None:
    rows = _items("reply.exceptions", value, most=len(MAP_DIRECTION_EXCEPTIONS))
    for at, each in rows:
        said = _fields(at, each, Exceptions)
        _one_of(f"{at}.reason", said["reason"], MAP_DIRECTION_EXCEPTIONS)
        _rev(f"{at}.entries", said["entries"])
    _CHECKS.distinct("reply.exceptions", [each["reason"] for _at, each in rows])


def _group(at: str, value: object, known: set[str]) -> None:
    group = _fields(at, value, Group)
    _maybe(f"{at}.path", group["path"], lambda where, said: wire._line(where, said, wire.MAP_PATH_MAX + 2))
    _rev(f"{at}.entries", group["entries"])
    for where, each in _items(f"{at}.features", group["features"], most=MAP_FEATURES_MAX):
        row = _fields(where, each, GroupFeature)
        _whole(f"{where}.entries", row["entries"], 1, group["entries"])
        if row["feature"] not in known:
            raise wire.MapInvalid(f"{where}.feature", "is in the list")
    _CHECKS.distinct(f"{at}.features", [row["feature"] for row in group["features"]])
    _whole(f"{at}.unassigned", group["unassigned"], 0, group["entries"])


def _remapping(value: object, reply: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> None:
    at = "reply.remapping"
    said = _fields(at, value, Remapping)
    _rev(f"{at}.version", said["version"])
    _count(f"{at}.accepted_at", said["accepted_at"])
    was = [_old_feature(where, each)["id"] for where, each in _items(f"{at}.features", said["features"], most=MAP_FEATURES_MAX)]
    _CHECKS.distinct(f"{at}.features", was)
    _breadth(f"{at}.breadth", said["breadth"])
    now = {entry["id"]: {member["feature"] for member in entry["features"]} for entry in entries}
    for where, each in _items(f"{at}.moved", said["moved"], most=len(entries)):
        moved = _fields(where, each, Moved)
        _entry_id(f"{where}.entry", moved["entry"])
        for name in ("before", "after"):
            for place, feature in _items(f"{where}.{name}", moved[name], most=MAP_FEATURES_MAX):
                _feature(place, feature)
            _CHECKS.distinct(f"{where}.{name}", moved[name])
        if not set(was).issuperset(moved["before"]):
            raise wire.MapInvalid(f"{where}.before", "names features of that version")
        if now.get(moved["entry"]) != set(moved["after"]) or set(moved["before"]) == set(moved["after"]):
            raise wire.MapInvalid(f"{where}.after", "is where the entry is now, and not where it was")
    _CHECKS.distinct(f"{at}.moved", [moved["entry"] for moved in said["moved"]])
    if said["version"] == reply["version"]:
        raise wire.MapInvalid(f"{at}.version", "is another version")


def check_history_reply(value: object) -> FeatureHistoryReply:
    reply = _fields("reply", value, FeatureHistoryReply)
    _about(reply)
    if reply["feature"] is not None:
        _old_feature("reply.feature", reply["feature"])
    _count("reply.total", reply["total"])
    _whole("reply.counted", reply["counted"], 0, reply["total"])
    entries = _entries(reply, most=min(reply["total"], wire.MAP_PAGE_MAX))
    here = reply["feature"]["id"] if reply["feature"] is not None else None
    for place, entry in enumerate(entries):
        ids = [member["feature"] for member in entry["features"]]
        if (here not in ids) if here is not None else ids:
            raise wire.MapInvalid(f"reply.entries.{place}.features", "have the one that was asked about")
        before = entries[place - 1]["at"] if place else None
        if place and entry["at"] is not None and (before is None or entry["at"] > before):
            raise wire.MapInvalid(f"reply.entries.{place}.at", "is newest first, and what has no time comes last")
    _maybe("reply.next_after", reply["next_after"], _entry_id)
    if reply["next_after"] is not None and (not entries or entries[-1]["id"] != reply["next_after"]):
        raise wire.MapInvalid("reply.next_after", "is the last of the page")
    return cast(FeatureHistoryReply, reply)


# ── What answers ──────────────────────────────────────────────────────────────────────────────────────────────────


def _windows(windows: Windows) -> dict[str, Window]:
    return {
        "current": {"after": windows.split, "through": windows.cutoff},
        "prior": {"after": windows.start, "through": windows.split},
    }


def evidence_with_checks(call: MapCall, view: MapView, until: int | None = None) -> Evidence:
    """`evidence_of` with what came of each approved check, for whoever says where work belongs. It keeps nothing either."""
    from tldrack.project_map.approved_results import approved_checks  # it reads the cases, which read this module

    return replace(evidence_of(call, view, until), approved=approved_checks(call, view))


def _read(call: MapCall, asked: Mapping[str, Any]) -> tuple[Mapped, dict[str, Any], int]:
    """The entries under the version that was asked for, what both replies open with, and the newest version."""
    store, project = call.rack.store, call.project.id
    now = int(store.clock())
    cutoff = asked.get("cutoff", now)
    if cutoff > now:
        raise MapRefused("ahead", "that cutoff is still to come")
    rules, latest = rules_of(store, project, asked.get("version"))
    view = store.read_as_of(project)
    evidence = evidence_with_checks(call, view)
    mapped = Mapped(body_of(evidence, cutoff), rules, Windows(cutoff, asked["days"]))
    said = {
        "project": view.project,
        "rev": view.rev,
        "read_at": max(evidence.read_at, cutoff),
        "cutoff": cutoff,
        "days": asked["days"],
        "windows": _windows(mapped.windows),
        "version": rules.version,
        "partial": evidence.partial,
        "coverage": [{"kind": kind, **evidence.coverage[kind]} for kind in MAP_EVIDENCE_KINDS],
    }
    return mapped, said, latest


def _project_direction(call: MapCall, asked: DirectionRequest) -> Mapping[str, Any]:
    store, project = call.rack.store, call.project.id
    mapped, said, latest = _read(call, asked)
    entries = [entry for window in reversed(MAP_WINDOWS) for entry in mapped.counted(window)]
    if len(entries) > wire.MAP_REPLY_MAX:
        raise MapRefused("full", TOO_MANY)
    # Else what the operator had when this window began: that is what an earlier look was made with.
    against = asked.get("against", version_at(store, project, mapped.windows.split))
    slots = slots_of(store, project)
    other = rules_of(store, project, against)[0] if against and against != mapped.rules.version else None
    reply = {
        **said,
        "latest": latest,
        **project_direction(mapped, slots),
        **_shown(mapped, entries),
        "remapping": remapping(mapped, other, slots) if other is not None else None,
    }
    call.check_on()
    return reply


def _feature_history(call: MapCall, asked: FeatureHistoryRequest) -> Mapping[str, Any]:
    mapped, said, _latest = _read(call, asked)
    feature = next((each for each in mapped.rules.features if each["id"] == asked["feature"]), None)
    if feature is None and asked["feature"] is not None:
        raise MapRefused("unknown_ref", "this version of the features has no such feature")
    held = feature_history(mapped, asked["feature"])
    start = 0
    if "after" in asked:
        start = next((place for place, entry in enumerate(held, 1) if entry.id == asked["after"]), 0)
        if not start:
            raise MapRefused("unknown_ref", NO_REF)
    page = held[start : start + asked["limit"]]
    slots = slots_of(call.rack.store, call.project.id)
    call.check_on()
    return {
        **said,
        "feature": {"id": feature["id"], "slot": slots[feature["id"]], "name": feature["name"]} if feature is not None else None,
        "total": len(held),
        "counted": sum(entry.exception is None for entry in held),
        **_shown(mapped, page),
        "next_after": page[-1].id if start + len(page) < len(held) else None,
    }


def _shown(mapped: Mapped, entries: Iterable[Entry]) -> dict[str, Any]:
    """Entries as the wire has them, with the questions that they name."""
    rows = [_shown_entry(mapped, entry) for entry in entries]
    named = mapped.body.questions
    refs = dict.fromkeys(asked["ref"] for row in rows for asked in row["questions"])
    return {"entries": rows, "questions": [{"ref": ref, "kind": named[ref].kind, "title": named[ref].title} for ref in refs]}


def _shown_entry(mapped: Mapped, entry: Entry) -> DirectionEntry:
    place, paths, rows = mapped.places[entry.id], paths_of(entry), entry.cited(mapped.windows.cutoff)
    return {
        "id": entry.id,
        "kind": entry.kind,
        "title": entry.title,
        "state": entry.state,
        "at": entry.at,
        "window": mapped.windows.of(entry.at),
        "exception": entry.exception,
        "features": [{"feature": feature, "by": by} for feature, by in place.features.items()],
        "unplaced": place.unplaced,
        "questions": _on(mapped.body, entry),
        "paths": list(paths[:MAP_ENTRY_PATHS_MAX]),
        "path_count": len(paths),
        "records": [_shown_row(row) for row in rows[:MAP_ENTRY_RECORDS_MAX]],
        "record_count": len(rows),
    }


def _on(body: Body, entry: Entry) -> list[Asked]:
    """The questions of an entry, those that it adds the most to first when there are more than a reply names."""
    asked: list[Asked] = [{"ref": ref, "place": body.places.get((entry.id, ref))} for ref in entry.questions]
    return sorted(asked, key=lambda each: -(each["place"] or 0))[:MAP_ENTRY_QUESTIONS_MAX]


def _shown_row(row: HistoryRecord) -> Cited:
    return {
        "ref": row.id.partition("@")[0],  # an idea has its revision in its locator
        "kind": row.kind,
        "locator": {name: said for name, said in row.locator.items() if name != "kind"},
        "title": row.title,
        "state": row.state,
        "at": row.effective_at,
        "standing": row.standing,
        "coverage": row.coverage,
        "proof": row.work is not None,
        "link": row.link,
    }


_ANSWERS: Mapping[str, tuple[Callable[[MapCall, Any], object], Callable[[object], object]]] = MappingProxyType(
    {
        "project_direction": (_project_direction, check_direction_reply),
        "feature_history": (_feature_history, check_history_reply),
    }
)
OPS: Mapping[str, Op] = MappingProxyType(
    {
        name: Op(MAP_DIRECTION_OPS[name], check_direction_request, for_no_session(answer, NOT_A_SESSION), check)
        for name, (answer, check) in _ANSWERS.items()
    }
)
