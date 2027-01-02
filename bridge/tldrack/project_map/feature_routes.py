"""The features of a project: the ops, what answers them, and the checks of both.

THE WIRE is `schemas/src/map-features.ts`, which owns every shape and what a page may send: see the notes there. This is its Python
twin. `schemas/tests/twins.test.ts` pins the constants and the fields, and both replay `schemas/tests/fixtures/map-features.json`.
What a feature is and where things belong: owned by `features.py`, see the note there.

A SESSION MAY LOOK AND TRY, AND NEVER ACCEPT. `features` and `preview_features` keep nothing, whoever asks. `commit_features` is the
operator's alone, and a request that names a pane is a session's, whatever else it carries.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any, TypedDict, cast

from tldrack.findings import FINDING_SUBMISSION_ID_RE
from tldrack.path_globs import alternatives
from tldrack.project_map import wire
from tldrack.project_map.access import NO_REF
from tldrack.project_map.features import (
    MAP_DRAFT_MAX,
    MAP_FEATURE_GLOBS_MAX,
    MAP_FEATURE_OVERRIDES_MAX,
    MAP_FEATURES_MAX,
    FeatureRules,
    Override,
    Proposed,
    Tally,
    affected,
    check_version,
    commit_rules,
    draft_features,
    observed,
    override_key,
    place,
    rules_of,
    settle,
    slots_of,
    tree_fault,
)
from tldrack.project_map.ops import MapCall, Op, for_no_session
from tldrack.project_map.store import MapRefused, MapStore
from tldrack.wire_checks import Checks, NotRequired

#: Of all globs of a list together. Of one of them: `path_globs.ALTERNATIVES_MAX`.
MAP_FEATURE_PATTERNS_MAX = 1000
MAP_FEATURE_ID_RE = re.compile(r"feature-[0-9a-f]{12}")
MAP_NEW_FEATURE_RE = re.compile(r"new-[1-9][0-9]{0,2}")
MAP_FEATURE_CHANGES = ("moved", "renamed")
MAP_FEATURE_OPS: Mapping[str, str] = MappingProxyType(
    {"features": "reader", "preview_features": "reader", "commit_features": "operator"}
)
NOT_A_SESSION = "only the operator accepts the features of a project: what a session proposes changes nothing"


class FeaturesRequest(TypedDict):
    op: str
    project: str
    limit: int
    version: NotRequired[int]
    rev: NotRequired[int]
    after: NotRequired[str]


class PreviewRequest(TypedDict):
    op: str
    project: str
    if_version: int
    features: list[Proposed]
    overrides: list[Override]
    limit: int
    rev: NotRequired[int]
    before: NotRequired[int]


class CommitRequest(TypedDict):
    op: str
    press: str
    project: str
    if_version: int
    features: list[Proposed]
    overrides: list[Override]


class Accepted(TypedDict):
    id: str
    slot: int
    name: str
    globs: list[str]
    parent: str | None


class Feature(TypedDict):
    id: str
    slot: int
    name: str
    globs: list[str]
    parent: str | None
    holds: Tally


class FeaturesReply(TypedDict):
    project: wire.ProjectRef
    rev: int
    version: int
    latest: int
    accepted_at: int | None
    features: list[Feature]
    overrides: list[Override]
    unassigned: Tally
    paths: list[str]
    next_after: str | None
    draft: list[Proposed]


class Before(TypedDict):
    name: str
    parent: str | None
    holds: Tally


class Previewed(TypedDict):
    id: str
    slot: int | None
    name: str
    globs: list[str]
    parent: str | None
    before: Before | None
    holds: Tally


class AffectedRecord(TypedDict):
    record: str
    rev: int
    title: str
    change: str
    before: list[str]
    after: list[str]


class Unassigned(TypedDict):
    before: Tally
    after: Tally


class PreviewReply(TypedDict):
    project: wire.ProjectRef
    rev: int
    version: int
    features: list[Previewed]
    removed: list[Feature]
    unassigned: Unassigned
    moved: int
    renamed: int
    affected: list[AffectedRecord]
    next_before: int | None


class CommitReply(TypedDict):
    ok: bool
    version: int
    accepted_at: int | None
    features: list[Accepted]
    overrides: list[Override]
    replayed: bool


class Current(TypedDict):
    kind: str
    version: int


_CHECKS = Checks(wire.MapInvalid)
_fields, _items, _match, _whole, _one_of = _CHECKS.fields, _CHECKS.items, _CHECKS.match, _CHECKS.whole, _CHECKS.one_of
_count, _rev, _path = wire._count, wire._rev, wire._path


# ── A list ────────────────────────────────────────────────────────────────────────────────────────────────────────


def _id(at: str, value: object, *, new: bool) -> None:
    """The id of a feature, or with `new` also the name of one that is not accepted yet."""
    if not (new and isinstance(value, str) and MAP_NEW_FEATURE_RE.fullmatch(value)):
        _match(at, value, MAP_FEATURE_ID_RE)


def _name(at: str, value: object) -> None:
    wire._line(at, value, wire.MAP_LINE_MAX)


def _globs(at: str, value: object) -> None:
    for each, glob in _items(at, value, most=MAP_FEATURE_GLOBS_MAX):
        _path(each, glob)
        patterns = alternatives(glob)
        if not patterns or not all(wire.MAP_PATH_RE.fullmatch(pattern) for pattern in patterns):
            raise wire.MapInvalid(each, "stays in the repository, and its braces are few")
    _CHECKS.distinct(at, cast("list[str]", value))


def _ids(at: str, value: object, *, new: bool) -> None:
    for each, item in _items(at, value, most=MAP_FEATURES_MAX):
        _id(each, item, new=new)
    _CHECKS.distinct(at, cast("list[str]", value))


def _parent(at: str, feature: Mapping[str, Any], *, new: bool) -> None:
    if feature["parent"] is not None:
        _id(f"{at}.parent", feature["parent"], new=new)


def _tree(at: str, features: list[Mapping[str, Any]], *, whole: bool = True) -> None:
    fault = tree_fault(features, whole=whole)
    if fault is not None:
        raise wire.MapInvalid(f"{at}.{fault[0]}.parent", fault[1])


def _overrides(at: str, value: object, *, new: bool) -> None:
    of = []
    for each, item in _items(at, value, most=MAP_FEATURE_OVERRIDES_MAX):
        said = _fields(each, item, Override)
        if said["path"] is not None:
            _path(f"{each}.path", said["path"])
        if said["record"] is not None:
            _match(f"{each}.record", said["record"], wire.MAP_RECORD_ID_RE)
        _ids(f"{each}.features", said["features"], new=new)
        if (said["path"] is None) == (said["record"] is None):
            raise wire.MapInvalid(each, "is of a path or of a record")
        of.append(override_key(cast(Override, said)))
    _CHECKS.distinct(at, of)


def _proposed(at: str, value: object, *, most: int = MAP_FEATURES_MAX, only_new: bool = False) -> None:
    for each, item in _items(at, value, most=most):
        feature = _fields(each, item, Proposed, optional=() if only_new else ("parent",))
        if only_new:
            _match(f"{each}.id", feature["id"], MAP_NEW_FEATURE_RE)
        else:
            _id(f"{each}.id", feature["id"], new=True)
        _name(f"{each}.name", feature["name"])
        _globs(f"{each}.globs", feature["globs"])
        if "parent" in feature:
            _parent(each, feature, new=True)


def _accepted(at: str, value: object, shape: type) -> None:
    for each, item in _items(at, value, most=MAP_FEATURES_MAX):
        feature = _fields(each, item, shape)
        _id(f"{each}.id", feature["id"], new=False)
        _rev(f"{each}.slot", feature["slot"])
        _name(f"{each}.name", feature["name"])
        _globs(f"{each}.globs", feature["globs"])
        _parent(each, feature, new=False)
        if "holds" in feature:
            _tally(f"{each}.holds", feature["holds"])


def _tally(at: str, value: object) -> None:
    tally = _fields(at, value, Tally)
    _count(f"{at}.paths", tally["paths"])
    _count(f"{at}.records", tally["records"])


def _list_together(at: str, said: Mapping[str, Any], *, kept: bool = True) -> None:
    """What the parts of a list may not say together. One that is not `kept` yet may name a parent that it leaves out."""
    features, overrides = said["features"], said["overrides"]
    ids = {feature["id"] for feature in features}
    _CHECKS.distinct(f"{at}.features", [feature["id"] for feature in features])
    _CHECKS.distinct(f"{at}.features", [feature["name"] for feature in features])
    if sum(len(alternatives(glob)) for feature in features for glob in feature["globs"]) > MAP_FEATURE_PATTERNS_MAX:
        raise wire.MapInvalid(f"{at}.features", f"have at most {MAP_FEATURE_PATTERNS_MAX} alternatives in all globs together")
    silent = [number for number, feature in enumerate(features) if "parent" not in feature]
    if silent and len(silent) < len(features):
        raise wire.MapInvalid(f"{at}.features.{silent[0]}.parent", "is there for every feature of a list, or for none")
    _tree(f"{at}.features", features, whole=kept)
    for number, override in enumerate(overrides):
        if not ids.issuperset(override["features"]):
            raise wire.MapInvalid(f"{at}.overrides.{number}.features", "names features of this list")


def _slots_once(at: str, features: list[Mapping[str, Any]]) -> None:
    slots = [feature["slot"] for feature in features if feature["slot"] is not None]
    if len(set(slots)) != len(slots):
        raise wire.MapInvalid(at, "have two places when they are two")


# ── A request ─────────────────────────────────────────────────────────────────────────────────────────────────────


def check_feature_request(value: object) -> Mapping[str, Any]:
    at = "request"
    said = _CHECKS.mapping(at, value)
    op = _one_of(f"{at}.op", said.get("op"), tuple(MAP_FEATURE_OPS))
    if op == "commit_features":
        asked = _fields(at, said, CommitRequest)
        _match(f"{at}.press", asked["press"], FINDING_SUBMISSION_ID_RE)
    else:
        shape, optional = (FeaturesRequest, ("version", "after")) if op == "features" else (PreviewRequest, ("before",))
        asked = _fields(at, {"limit": wire.MAP_PAGE_DEFAULT, **said}, shape, optional=("rev", *optional))
    _match(f"{at}.project", asked["project"], wire.MAP_PROJECT_ID_RE)
    if op != "features":
        _count(f"{at}.if_version", asked["if_version"])
        _proposed(f"{at}.features", asked["features"])
        _overrides(f"{at}.overrides", asked["overrides"], new=True)
    if op != "commit_features":
        _whole(f"{at}.limit", asked["limit"], 1, wire.MAP_PAGE_MAX)
    for name, check in (("version", _rev), ("rev", _count), ("after", _path), ("before", _rev)):
        if name in asked:
            check(f"{at}.{name}", asked[name])
    if op != "features":
        _list_together(at, asked, kept=False)
    for name in ("after", "before"):
        if name in asked and ("rev" not in asked or (name == "before" and asked["before"] > asked["rev"])):
            raise wire.MapInvalid(f"{at}.{name}", "is of the revision of the first page")
    return asked


# ── The replies ───────────────────────────────────────────────────────────────────────────────────────────────────


def check_features_reply(value: object) -> FeaturesReply:
    reply = _fields("reply", value, FeaturesReply)
    wire.check_project(reply["project"], "reply.project")
    for name in ("rev", "version", "latest"):
        _count(f"reply.{name}", reply[name])
    wire._maybe("reply.accepted_at", reply["accepted_at"], _count)
    _accepted("reply.features", reply["features"], Feature)
    _overrides("reply.overrides", reply["overrides"], new=False)
    _tally("reply.unassigned", reply["unassigned"])
    for at, path in _items("reply.paths", reply["paths"], most=wire.MAP_PAGE_MAX):
        _path(at, path)
    wire._maybe("reply.next_after", reply["next_after"], _path)
    _proposed("reply.draft", reply["draft"], most=MAP_DRAFT_MAX, only_new=True)
    if reply["version"] > reply["latest"]:
        raise wire.MapInvalid("reply.version", "is not newer than the newest")
    _accepted_at(reply)
    if reply["version"] == 0 and (reply["features"] or reply["overrides"]):
        raise wire.MapInvalid("reply.features", "are there once a list was accepted")
    _list_together("reply", reply)
    _slots_once("reply.features", reply["features"])
    paths = reply["paths"]
    if paths != sorted(set(paths)):
        raise wire.MapInvalid("reply.paths", "are in order, each once")
    if len(paths) > reply["unassigned"]["paths"]:
        raise wire.MapInvalid("reply.paths", "are no more than there are")
    if reply["next_after"] is not None and paths[-1:] != [reply["next_after"]]:
        raise wire.MapInvalid("reply.next_after", "is the last of the page")
    _CHECKS.distinct("reply.draft", [feature["id"] for feature in reply["draft"]])
    _tree("reply.draft", reply["draft"])
    return cast(FeaturesReply, reply)


def _accepted_at(reply: Mapping[str, Any]) -> None:
    if (reply["version"] == 0) != (reply["accepted_at"] is None):
        raise wire.MapInvalid("reply.accepted_at", "is there once a list was accepted")


def check_preview_reply(value: object) -> PreviewReply:
    reply = _fields("reply", value, PreviewReply)
    wire.check_project(reply["project"], "reply.project")
    _count("reply.rev", reply["rev"])
    _count("reply.version", reply["version"])
    for at, item in _items("reply.features", reply["features"], most=MAP_FEATURES_MAX):
        _previewed(at, item)
    _accepted("reply.removed", reply["removed"], Feature)
    unassigned = _fields("reply.unassigned", reply["unassigned"], Unassigned)
    _tally("reply.unassigned.before", unassigned["before"])
    _tally("reply.unassigned.after", unassigned["after"])
    _count("reply.moved", reply["moved"])
    _count("reply.renamed", reply["renamed"])
    rows = [(at, _affected(at, item)) for at, item in _items("reply.affected", reply["affected"], most=wire.MAP_PAGE_MAX)]
    wire._maybe("reply.next_before", reply["next_before"], _rev)
    features, removed = reply["features"], [feature["id"] for feature in reply["removed"]]
    after = {feature["id"] for feature in features}
    before = {*removed, *(feature["id"] for feature in features if feature["before"] is not None)}
    _CHECKS.distinct("reply.features", [feature["id"] for feature in features])
    _slots_once("reply.features", [*features, *reply["removed"]])
    if len(set(removed)) != len(removed) or not after.isdisjoint(removed):
        raise wire.MapInvalid("reply.removed", "are not in the list")
    _tree("reply.features", features)
    parents = [(f"features.{n}.before", each["before"]) for n, each in enumerate(features) if each["before"] is not None]
    parents += [(f"removed.{n}", each) for n, each in enumerate(reply["removed"])]
    for at, each in parents:
        if each["parent"] is not None and each["parent"] not in before:
            raise wire.MapInvalid(f"reply.{at}.parent", "names a feature that there is")
    last = reply["rev"] + 1
    for at, row in rows:
        if row["rev"] >= last:
            raise wire.MapInvalid(f"{at}.rev", "is not newer than the view, and the newest comes first")
        last = row["rev"]
        if not before.issuperset(row["before"]):
            raise wire.MapInvalid(f"{at}.before", "names features that there are")
        if not after.issuperset(row["after"]):
            raise wire.MapInvalid(f"{at}.after", "names features of the list")
    for name in MAP_FEATURE_CHANGES:
        if sum(row["change"] == name for _at, row in rows) > reply[name]:
            raise wire.MapInvalid(f"reply.{name}", "counts all of them")
    if reply["next_before"] is not None and (not rows or rows[-1][1]["rev"] != reply["next_before"]):
        raise wire.MapInvalid("reply.next_before", "is the last of the page")
    return cast(PreviewReply, reply)


def _previewed(at: str, value: object) -> None:
    feature = _fields(at, value, Previewed)
    _id(f"{at}.id", feature["id"], new=True)
    wire._maybe(f"{at}.slot", feature["slot"], _rev)
    _name(f"{at}.name", feature["name"])
    _globs(f"{at}.globs", feature["globs"])
    _parent(at, feature, new=True)
    if feature["before"] is not None:
        before = _fields(f"{at}.before", feature["before"], Before)
        _name(f"{at}.before.name", before["name"])
        _parent(f"{at}.before", before, new=False)
        _tally(f"{at}.before.holds", before["holds"])
    _tally(f"{at}.holds", feature["holds"])
    if (MAP_NEW_FEATURE_RE.fullmatch(feature["id"]) is not None) != (feature["slot"] is None):
        raise wire.MapInvalid(f"{at}.slot", "is there for a feature that has one")
    if feature["slot"] is None and feature["before"] is not None:
        raise wire.MapInvalid(f"{at}.before", "is of a feature that there is")


def _affected(at: str, value: object) -> AffectedRecord:
    row = _fields(at, value, AffectedRecord)
    _match(f"{at}.record", row["record"], wire.MAP_RECORD_ID_RE)
    _rev(f"{at}.rev", row["rev"])
    _name(f"{at}.title", row["title"])
    _one_of(f"{at}.change", row["change"], MAP_FEATURE_CHANGES)
    _ids(f"{at}.before", row["before"], new=False)
    _ids(f"{at}.after", row["after"], new=True)
    if (row["change"] == "renamed") != (set(row["before"]) == set(row["after"])):
        raise wire.MapInvalid(f"{at}.change", "is what the two lists say")
    return cast(AffectedRecord, row)


def check_commit_reply(value: object) -> CommitReply:
    reply = _fields("reply", value, CommitReply)
    wire._ok(reply)
    _count("reply.version", reply["version"])
    wire._maybe("reply.accepted_at", reply["accepted_at"], _count)
    _accepted("reply.features", reply["features"], Accepted)
    _overrides("reply.overrides", reply["overrides"], new=False)
    _CHECKS.boolean("reply.replayed", reply["replayed"])
    _accepted_at(reply)
    _list_together("reply", reply)
    _slots_once("reply.features", reply["features"])
    return cast(CommitReply, reply)


def check_features_error(value: object) -> wire.ErrorReply:
    return wire.check_part_refusal(value, "features", Current, lambda at, current: _count(f"{at}.version", current["version"]))


# ── What answers ──────────────────────────────────────────────────────────────────────────────────────────────────


def _features(call: MapCall, asked: FeaturesRequest) -> FeaturesReply:
    store, project = call.rack.store, call.project.id
    rules, latest = rules_of(store, project, asked.get("version"))
    view = store.read_as_of(project, rev=asked.get("rev"))
    placed = place(rules, observed(view))
    loose = [path for path, held in placed.paths.items() if not held]
    start = bisect_right(loose, asked["after"]) if "after" in asked else 0
    page = loose[start : start + asked["limit"]]
    slots = slots_of(store, project)
    return {
        "project": view.project,
        "rev": view.rev,
        "version": rules.version,
        "latest": latest,
        "accepted_at": rules.at,
        "features": [{**_with_slot(each, slots), "holds": placed.tally(each["id"])} for each in rules.features],
        "overrides": list(rules.overrides),
        "unassigned": placed.unassigned(),
        "paths": page,
        "next_after": page[-1] if start + len(page) < len(loose) else None,
        "draft": draft_features(rules, placed.paths) if rules.version == latest else [],
    }


def _preview_features(call: MapCall, asked: PreviewRequest) -> PreviewReply:
    store, project = call.rack.store, call.project.id
    now, latest = rules_of(store, project)
    check_version(latest, asked["if_version"])
    slots = slots_of(store, project)
    then = settle(_rules_asked(store, project, asked), now, slots)
    view = store.read_as_of(project, rev=asked.get("rev"))
    seen = observed(view)
    before, after = place(now, seen), place(then, seen)
    was = {feature["id"]: feature for feature in now.features}
    stays = {feature["id"] for feature in then.features}
    found = affected(seen, (now, before), (then, after))
    left = [each for each in found if "before" not in asked or each.record.rev < asked["before"]]
    page = left[: asked["limit"]]
    return {
        "project": view.project,
        "rev": view.rev,
        "version": latest,
        "features": [
            {
                "id": each["id"],
                "slot": slots.get(each["id"]),
                "name": each["name"],
                "globs": each["globs"],
                "parent": each.get("parent"),
                "before": {
                    "name": was[each["id"]]["name"],
                    "parent": was[each["id"]].get("parent"),
                    "holds": before.tally(each["id"]),
                }
                if each["id"] in was
                else None,
                "holds": after.tally(each["id"]),
            }
            for each in then.features
        ],
        "removed": [
            {**_with_slot(each, slots), "holds": before.tally(each["id"])} for each in now.features if each["id"] not in stays
        ],
        "unassigned": {"before": before.unassigned(), "after": after.unassigned()},
        "moved": sum(each.moved for each in found),
        "renamed": sum(not each.moved for each in found),
        "affected": [
            {
                "record": each.record.id,
                "rev": each.record.rev,
                "title": each.record.title,
                "change": "moved" if each.moved else "renamed",
                "before": list(each.before),
                "after": list(each.after),
            }
            for each in page
        ],
        "next_before": page[-1].record.rev if len(left) > len(page) else None,
    }


def _commit_features(call: MapCall, asked: CommitRequest) -> CommitReply:
    store, project = call.rack.store, call.project.id
    rules = _rules_asked(store, project, asked)
    kept, replayed = commit_rules(store, project, rules, if_version=asked["if_version"], press=asked["press"], asked=asked)
    slots = slots_of(store, project)
    return {
        "ok": True,
        "version": kept.version,
        "accepted_at": kept.at,
        "features": [_with_slot(each, slots) for each in kept.features],
        "overrides": list(kept.overrides),
        "replayed": replayed,
    }


def _rules_asked(store: MapStore, project: str, asked: PreviewRequest | CommitRequest) -> FeatureRules:
    """The list of a request. A record that it names has to be the project's: nothing removes one, so it stays so."""
    records = {each["record"] for each in asked["overrides"] if each["record"] is not None}
    if records - store.read_as_of(project).items(records).keys():
        raise MapRefused("unknown_ref", NO_REF)
    return FeatureRules(features=tuple(asked["features"]), overrides=tuple(asked["overrides"]))


def _with_slot(feature: Proposed, slots: Mapping[str, int]) -> Accepted:
    return {
        "id": feature["id"],
        "slot": slots[feature["id"]],
        "name": feature["name"],
        "globs": feature["globs"],
        "parent": feature.get("parent"),
    }


_ANSWERS: Mapping[str, tuple[Callable[[MapCall, Any], object], Callable[[object], object]]] = MappingProxyType(
    {
        "features": (_features, check_features_reply),
        "preview_features": (_preview_features, check_preview_reply),
        "commit_features": (for_no_session(_commit_features, NOT_A_SESSION), check_commit_reply),
    }
)
OPS: Mapping[str, Op] = MappingProxyType(
    {name: Op(MAP_FEATURE_OPS[name], check_feature_request, answer, check) for name, (answer, check) in _ANSWERS.items()}
)
