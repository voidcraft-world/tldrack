"""The features of a project: a home for each part of its work, which the operator names, orders and draws the borders of.

A FEATURE is a name and the path globs that are its own. Its `id` and its `slot`, the place that a picture of the project gives it,
are made once and never change, also when it is renamed, moved in the list, given other globs, or left out and brought back. No other
feature ever gets either. The file holds that (`map_features`, rack_db.py V48), not the code.

A VERSION is the whole list with its overrides, as the operator accepted it. None is edited or removed, so what was said under an older
one can be worked out again, and bringing back an older list is one more version. They are the operator's settings: no event of the
project, no revision of it, and never a file in the repository. Version 0 is a project with no features yet.

A FEATURE MAY HAVE ONE PARENT, another feature of the same list, and one whose parent is None is at the top. A version is then a tree, and a
flat list is a tree of one level. To go under another is a change of the list like a new name, so the id and the slot stay. When a list
leaves a parent out, each child that still names it goes up to the nearest feature above that stays, or to the top (`settle`). The
sender can name another parent instead. A parent says nothing of where things belong: no glob goes up to it or down from it.

NO LIST FLATTENS A TREE IN SILENCE. A page from before there were parents sends none, and not even None. That is what it always was while no
feature has a parent, and is refused once one has (`settle`). What is read has a parent for every feature, so an older flat list that
is read and sent again does flatten it. In the file a feature at the top has no `parent`, as in every list from before.

WHERE THINGS BELONG IS NEVER STORED. It is worked out of a version and of what the map holds at a revision (`place`), so the same two
always give the same answer:

- a path belongs to every feature with a glob that matches it, so to several or to none. The dialect: owned by `tldrack/path_globs.py`;
- a record belongs wherever one of its paths does: those of its scope, and the files that it cites;
- an override says it outright, of one path or of one record, and what it says takes the place of the globs. An empty one puts it
  nowhere on purpose.

WHAT NO FEATURE EXPLAINS IS UNASSIGNED, which is an answer with a count and never left out. So is a record that names no path. A path of
a merge can be a directory with a change somewhere under it (`merge_scope.py`): it is matched as it is written, and a glob that only
fits something deeper does not take it, because nothing says that the change was there.

ONLY `commit_rules` CHANGES A FEATURE, and only the operator's press gets there (`feature_routes.py`). `draft_features` proposes some
for what is unassigned, out of the paths alone. A draft is kept nowhere, whoever wrote it, and does nothing until it is accepted.

ONE PROJECT'S FEATURES ARE ITS OWN. Every statement names the project, and an id of another one is refused as one that never was.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cached_property
from typing import Any, NamedTuple, TypedDict, cast

from tldrack.findings import compact_json
from tldrack.path_globs import GlobSet
from tldrack.project_map.store import MapRefused, MapStore, MapView, cover_in, refuse_erased, switched_on_in, writing
from tldrack.project_map.wire import MAP_LINE_MAX, MAP_PATH_MAX
from tldrack.wire_checks import NotRequired

MAP_FEATURES_MAX = 100
MAP_FEATURE_GLOBS_MAX = 20
MAP_FEATURE_OVERRIDES_MAX = 300
#: Versions of one project.
MAP_FEATURE_VERSIONS_MAX = 1000
#: Features that one draft proposes.
MAP_DRAFT_MAX = 12
NO_PARENTS = (
    "the features are a tree, and this list does not say where each of them is: reload the page, or read the features again"
)
#: What the id of a feature that is not accepted yet starts with. A version has none.
NEW = "new-"


class Proposed(TypedDict):
    """A feature as the operator sends it: one that there is by its id, a new one by a name such as `new-1`. Its parent the same way, and
    None is the top. Only a list that was sent can have none at all, and then no feature of it has (`settle`)."""

    id: str
    name: str
    globs: list[str]
    parent: NotRequired[str | None]


class Override(TypedDict):
    """Where one path or one record belongs, whatever the globs say. Exactly one of the two is there."""

    path: str | None
    record: str | None
    features: list[str]


@dataclass(frozen=True)
class FeatureRules:
    """One version (module note). `features` are in the operator's order."""

    version: int = 0
    at: int | None = None
    features: tuple[Proposed, ...] = ()
    overrides: tuple[Override, ...] = ()

    @cached_property
    def _globs(self) -> GlobSet:
        globs = GlobSet()
        for place, feature in enumerate(self.features):
            for glob in feature["globs"]:
                globs.add(glob, place)
        return globs

    @cached_property
    def _said(self) -> dict[str, tuple[str, ...]]:
        """The overrides by what they are of. No path is the id of a record: that is checked beside it."""
        order = {feature["id"]: place for place, feature in enumerate(self.features)}
        return {override_key(each): tuple(sorted(each["features"], key=order.__getitem__)) for each in self.overrides}

    def says(self) -> dict[str, Any]:
        """What makes two versions the same, and what the file holds of one (module note)."""
        features = [{name: said for name, said in each.items() if (name, said) != ("parent", None)} for each in self.features]
        return {"features": features, "overrides": list(self.overrides)}


def override_key(override: Override) -> str:
    return f"path:{override['path']}" if override["path"] is not None else f"record:{override['record']}"


# ── The tree ──────────────────────────────────────────────────────────────────────────────────────────────────────


def tree_fault(features: Sequence[Mapping[str, Any]], *, whole: bool = True) -> tuple[int, str] | None:
    """The first feature whose parent cannot be, by its place in the list, and the rule that it breaks. None: the list is a tree. Without
    `whole`, a parent that has an id may be missing: only `settle`, which knows the list that there is, can say whether it just left."""
    above = _above_each(features)
    for at, feature in enumerate(features):
        parent = feature.get("parent")
        if parent == feature["id"]:
            return at, "is another feature, not the feature itself"
        if parent is not None and parent not in above and (whole or parent.startswith(NEW)):
            return at, "names a feature of this list"
    for at, feature in enumerate(features):
        if feature["id"] in _ancestors(above, feature["id"]):
            return at, "makes no loop: the features above this one come back to it"
    return None


def settle(rules: FeatureRules, now: FeatureRules, slots: Collection[str]) -> FeatureRules:
    """A list that was sent, as it would be kept after `now`, with a parent or None for each: a child whose parent leaves goes up (module
    note). Refuses a feature that the project never had, a list without parents after a tree, and what is no tree then. Only a child that
    has that parent now goes up: to go under one that is not in the list is refused like any other."""
    check_known(rules, slots)
    if any("parent" not in each for each in rules.features) and any(each.get("parent") for each in now.features):
        raise MapRefused("bad_transition", NO_PARENTS)
    stays, above = {feature["id"] for feature in rules.features}, _above_each(now.features)
    features = []
    for feature in rules.features:
        parent = feature.get("parent")
        if parent is not None and parent not in stays and above.get(feature["id"]) == parent:
            parent = next((each for each in _ancestors(above, feature["id"]) if each in stays), None)
        features.append(_under(feature, parent))
    fault = tree_fault(features)
    if fault is not None:
        raise MapRefused("invalid", f"request.features.{fault[0]}.parent {fault[1]}")
    return replace(rules, features=tuple(features))


def branches_of(features: Iterable[Mapping[str, Any]]) -> dict[str, tuple[str, ...]]:
    """The branches that each feature of a tree is in: its own, and that of each feature above it, the nearest first."""
    above = _above_each(features)
    return {feature: (feature, *_ancestors(above, feature)) for feature in above}


def _above_each(features: Iterable[Mapping[str, Any]]) -> dict[str, str | None]:
    return {feature["id"]: feature.get("parent") for feature in features}


def _ancestors(above: Mapping[str, str | None], feature: str) -> list[str]:
    """What is above a feature, the nearest first. In a loop it is each once, the feature itself too when it is part of it."""
    found: dict[str, None] = {}
    parent = above.get(feature)
    while parent is not None and parent not in found:
        found[parent] = None
        parent = above.get(parent)
    return list(found)


def _under(feature: Proposed, parent: str | None) -> Proposed:
    return {"id": feature["id"], "name": feature["name"], "globs": feature["globs"], "parent": parent}


# ── Where things belong ───────────────────────────────────────────────────────────────────────────────────────────


def features_for_path(rules: FeatureRules, path: str) -> tuple[str, ...]:
    """The features that a path belongs to, in the operator's order. None: it is unassigned."""
    said = rules._said.get(f"path:{path}")
    if said is not None:
        return said
    return tuple(rules.features[place]["id"] for place in sorted(rules._globs.owners(path)))


def features_for_record(rules: FeatureRules, record: str) -> tuple[str, ...] | None:
    """What an override says of a record, in the operator's order. None: none is of it, and its paths say where it belongs."""
    return rules._said.get(f"record:{record}")


class Observed(NamedTuple):
    """A record of the map, with the paths that it is about."""

    id: str
    rev: int
    title: str
    paths: tuple[str, ...]


class Seen(NamedTuple):
    """What the map holds at one revision. `records` are newest first, and `paths` are in order."""

    records: tuple[Observed, ...]
    paths: tuple[str, ...]


def observed(view: MapView) -> Seen:
    """Every record of a view with its paths, and every path that a record or a file that was read names. It opens nothing."""
    records: list[dict[str, Any]] = []
    files: dict[str, str] = {}
    for item in view.current():
        locator = item.get("locator")
        if locator is None:
            if "kind" in item:  # and no link
                records.append(item)
        elif locator["kind"] == "file" and item["coverage"]["state"] == "covered":
            files[item["id"]] = locator["path"]
    found = []
    for item in records:
        cited = (files[ref] for ref in (*item["evidence"], item.get("origin")) if ref in files)
        paths = dict.fromkeys((*(item["scope"] or {}).get("paths", ()), *cited))
        found.append(Observed(item["id"], item["rev"], item["title"], tuple(paths)))
    return Seen(tuple(found), tuple(sorted({*files.values(), *(path for each in found for path in each.paths)})))


class Tally(TypedDict):
    paths: int
    records: int


@dataclass(frozen=True)
class Placed:
    """Where each path and each record of `Seen` belongs under one version, in the same order."""

    paths: Mapping[str, tuple[str, ...]]
    records: Mapping[str, tuple[str, ...]]

    @cached_property
    def _counts(self) -> tuple[Counter[str], Counter[str]]:
        paths, records = (Counter(feature for held in of.values() for feature in held) for of in (self.paths, self.records))
        return paths, records

    def tally(self, feature: str) -> Tally:
        paths, records = self._counts
        return {"paths": paths[feature], "records": records[feature]}

    def unassigned(self) -> Tally:
        paths, records = (sum(not held for held in of.values()) for of in (self.paths, self.records))
        return {"paths": paths, "records": records}


def place(rules: FeatureRules, seen: Seen) -> Placed:
    """Work out where everything belongs (module note)."""
    paths = {path: features_for_path(rules, path) for path in seen.paths}
    order = {feature["id"]: at for at, feature in enumerate(rules.features)}
    records = {}
    for record in seen.records:
        said = features_for_record(rules, record.id)
        held = said if said is not None else {feature for path in record.paths for feature in paths[path]}
        records[record.id] = tuple(sorted(held, key=order.__getitem__))
    return Placed(paths, records)


class Affected(NamedTuple):
    """A record that other rules would change. `moved`: it would belong elsewhere. Else a feature that it stays in has another name."""

    record: Observed
    moved: bool
    before: tuple[str, ...]
    after: tuple[str, ...]


def affected(seen: Seen, before: tuple[FeatureRules, Placed], after: tuple[FeatureRules, Placed]) -> list[Affected]:
    """What changes from one version to another, newest first. A feature that is only somewhere else in the list changes nothing."""
    names = [{feature["id"]: feature["name"] for feature in rules.features} for rules, _placed in (before, after)]
    found = []
    for record in seen.records:
        was, now = before[1].records[record.id], after[1].records[record.id]
        moved = set(was) != set(now)
        if moved or any(names[0][feature] != names[1][feature] for feature in now):
            found.append(Affected(record, moved, was, now))
    return found


# ── What is kept ──────────────────────────────────────────────────────────────────────────────────────────────────


def rules_of(store: MapStore, project: str, version: int | None = None) -> tuple[FeatureRules, int]:
    """A version of a project's features, or the newest, and the number of the newest."""
    with store.db.read() as conn:
        latest = _latest(conn, project)
        if version is not None and version > latest:
            raise MapRefused("ahead", "the features have no such version yet")
        return _rules(conn, project, latest if version is None else version), latest


def versions_of(store: MapStore, project: str) -> Iterator[FeatureRules]:
    """Every version of a project's features, the newest first."""
    with store.db.read() as conn:
        rows = conn.execute(
            "SELECT version, at, rules FROM map_feature_versions WHERE project = ? ORDER BY version DESC", (project,)
        )
        for row in rows:
            yield _read(row["version"], row)


def version_at(store: MapStore, project: str, at: int) -> int:
    """The version that was the newest at this time, or 0: there was none yet."""
    with store.db.read() as conn:
        row = conn.execute(
            "SELECT MAX(version) FROM map_feature_versions WHERE project = ? AND at <= ?", (project, at)
        ).fetchone()
    return cast(int, row[0] or 0)


def slots_of(store: MapStore, project: str) -> dict[str, int]:
    """The place of every feature that the project has or had."""
    with store.db.read() as conn:
        return _slots(conn, project)


def commit_rules(
    store: MapStore, project: str, rules: FeatureRules, *, if_version: int, press: str, asked: object
) -> tuple[FeatureRules, bool]:
    """Accept a list as the next version, all of it or nothing, and give what is new in it an id and a place. What was accepted, and
    whether it was before: the same press again, or a list that is what there is, stores nothing. Who may: the route asks."""
    digest = hashlib.sha256(compact_json(asked).encode("utf-8")).hexdigest()
    with writing(store.db) as conn:
        switched_on_in(conn, project)
        pressed = conn.execute(
            "SELECT version, asked FROM map_feature_versions WHERE project = ? AND press = ?", (project, press)
        ).fetchone()
        if pressed is not None:
            if pressed["asked"] != digest:
                raise MapRefused("press_conflict", "this press was used for something else")
            return _rules(conn, project, pressed["version"]), True
        latest = _latest(conn, project)
        now = _rules(conn, project, latest)
        cover = cover_in(conn, project)  # an old tab can still have a name that was erased
        for feature in rules.features:
            refuse_erased(cover, feature, feature["id"])
        if now.says() == rules.says():
            return now, True
        check_version(latest, if_version)
        if latest >= MAP_FEATURE_VERSIONS_MAX:
            raise MapRefused("full", f"the features of a project have at most {MAP_FEATURE_VERSIONS_MAX} versions")
        slots = _slots(conn, project)
        rules = settle(rules, now, slots)
        ids = _made(conn, project, rules, store, slots)
        kept = FeatureRules(
            latest + 1,
            int(store.clock()),
            tuple(
                _under({**feature, "id": ids[feature["id"]]}, ids[parent] if (parent := feature.get("parent")) else None)
                for feature in rules.features
            ),
            tuple({**each, "features": [ids[feature] for feature in each["features"]]} for each in rules.overrides),
        )
        conn.execute(
            "INSERT INTO map_feature_versions (project, version, at, press, asked, rules) VALUES (?, ?, ?, ?, ?, ?)",
            (project, kept.version, kept.at, press, digest, compact_json(kept.says())),
        )
        return kept, False


def check_version(latest: int, if_version: int) -> None:
    if latest != if_version:
        raise MapRefused("stale_rev", "the features have changed since that version", {"kind": "features", "version": latest})


def check_known(rules: FeatureRules, slots: Collection[str]) -> None:
    """Refuse a feature that the project never had. One that an older version has may come back."""
    if any(not feature["id"].startswith(NEW) and feature["id"] not in slots for feature in rules.features):
        raise MapRefused("unknown_ref", "this project never had such a feature")


def _made(conn: sqlite3.Connection, project: str, rules: FeatureRules, store: MapStore, slots: dict[str, int]) -> dict[str, str]:
    """The id of each feature of a list. One that is new gets its own, and the next place that no feature ever had."""
    ids = {}
    for feature in rules.features:
        made = feature["id"]
        if made.startswith(NEW):
            made = store.new_id("feature")
            while made in slots:
                made = store.new_id("feature")
            slots[made] = max(slots.values(), default=0) + 1
            conn.execute("INSERT INTO map_features (project, id, slot) VALUES (?, ?, ?)", (project, made, slots[made]))
        ids[feature["id"]] = made
    return ids


def _latest(conn: sqlite3.Connection, project: str) -> int:
    row = conn.execute("SELECT MAX(version) FROM map_feature_versions WHERE project = ?", (project,)).fetchone()
    return cast(int, row[0] or 0)


def _slots(conn: sqlite3.Connection, project: str) -> dict[str, int]:
    return {row["id"]: row["slot"] for row in conn.execute("SELECT id, slot FROM map_features WHERE project = ?", (project,))}


def _rules(conn: sqlite3.Connection, project: str, version: int) -> FeatureRules:
    row = conn.execute(
        "SELECT at, rules FROM map_feature_versions WHERE project = ? AND version = ?", (project, version)
    ).fetchone()
    if row is None:
        return FeatureRules()
    return _read(version, row)


def _read(version: int, row: sqlite3.Row) -> FeatureRules:
    held = json.loads(row["rules"])
    return FeatureRules(
        version, row["at"], tuple(_under(each, each.get("parent")) for each in held["features"]), tuple(held["overrides"])
    )


# ── A draft ───────────────────────────────────────────────────────────────────────────────────────────────────────


def draft_features(rules: FeatureRules, paths: Iterable[str]) -> list[Proposed]:
    """Features for the paths that no rule says anything of: one for each directory at the top, with those opened up that hold more than
    a quarter of them, or that hold what has a feature already, as long as there are no more than MAP_DRAFT_MAX. Files beside opened
    directories are proposed by name, and only when they fit in one feature. What is left over stays unassigned. The same paths
    always give the same draft."""
    return _Draft(rules, paths).features()


class _Draft:
    def __init__(self, rules: FeatureRules, paths: Iterable[str]) -> None:
        self.most = min(MAP_DRAFT_MAX, MAP_FEATURES_MAX - len(rules.features))
        self.names = {feature["name"] for feature in rules.features}
        #: Paths below each directory, the directories and the files in it, and the directories that hold a path with a feature.
        self.size: Counter[str] = Counter()
        self.directories: defaultdict[str, set[str]] = defaultdict(set)
        self.files: defaultdict[str, list[str]] = defaultdict(list)
        self.shared: set[str] = set()
        loose = []
        for path in paths:
            if features_for_path(rules, path):
                self.shared.update(_above(path))
            elif f"path:{path}" not in rules._said:  # the operator put it nowhere
                loose.append(path)
        for path in loose:
            child = path
            for directory in _above(path):
                self.size[directory] += 1
                if child != path:
                    self.directories[directory].add(child)
                child = directory
        for path in sorted(loose):
            if path not in self.size:  # a directory that a merge was folded into is no file
                self.files[path.rpartition("/")[0]].append(path)

    def features(self) -> list[Proposed]:
        if self.most < 1 or not self.size:
            return []
        # Each is a directory with all that is below it, or only the files that are right in it.
        whole, files, _all = self._inside("")
        while True:
            opened = [(each, *self._opened(each)) for each in whole if self._is_wide(each)]
            fits = [
                (directory, inner, beside)
                for directory, inner, beside, explained in opened
                if explained
                and ((inner and len(inner) + len(beside) > 1) or directory in self.shared)
                and len(whole) - 1 + len(inner) + len(files) + len(beside) <= self.most
            ]
            if not fits:
                break
            directory, inner, beside = min(fits, key=lambda each: (each[0] not in self.shared, -self.size[each[0]], each[0]))
            whole = [each for each in whole if each != directory] + inner
            files += beside
        weights = [(self.size[each], each, True) for each in whole] + [(len(self.files[each]), each, False) for each in files]
        kept = sorted(weights, key=lambda each: (-each[0], each[1], each[2]))[: self.most]
        found: list[Proposed] = []
        for _weight, directory, all_of_it in sorted(kept, key=lambda each: (each[1], each[2])):
            globs = [f"{_literal(directory)}/**"] if all_of_it else [_literal(path) for path in self.files[directory]]
            globs = [glob for glob in dict.fromkeys(globs) if len(glob) <= MAP_PATH_MAX]
            if globs:
                name = directory if all_of_it else f"Files in {directory}" if directory else "Files at the top"
                found.append({"id": f"{NEW}{len(found) + 1}", "name": self._name(name), "globs": globs, "parent": None})
        return found

    def _is_wide(self, directory: str) -> bool:
        return directory in self.shared or self.size[directory] * 4 > self.size[""]

    def _opened(self, directory: str) -> tuple[list[str], list[str], bool]:
        """What is in a directory. One with nothing but another directory in it is passed through, as long as no part of it has a home."""
        while directory not in self.shared and len(self.directories[directory]) == 1 and not self.files[directory]:
            (directory,) = self.directories[directory]
        return self._inside(directory)

    def _inside(self, directory: str) -> tuple[list[str], list[str], bool]:
        """The directories right in this one, this one itself when it has files that can be named, and whether those two are all of it."""
        files = len(self.files[directory])
        explained = files <= MAP_FEATURE_GLOBS_MAX
        return sorted(self.directories[directory]), [directory] if files and explained else [], explained

    def _name(self, wanted: str) -> str:
        name = wanted.strip()
        name = name if len(name) <= MAP_LINE_MAX - 8 else f"…{name[8 - MAP_LINE_MAX :].strip()}"
        tried, number = name, 1
        while tried in self.names:
            number += 1
            tried = f"{name} ({number})"
        self.names.add(tried)
        return tried


def _above(path: str) -> Iterable[str]:
    """The directories that a path is in, the nearest first, and the top, which is the empty one, last."""
    while path:
        path = path.rpartition("/")[0]
        yield path


def _literal(path: str) -> str:
    """A glob that matches this path. A brace cannot be escaped, so it is any one character."""
    return "".join(f"[{each}]" if each in "*?[" else "?" if each == "{" else each for each in path)
