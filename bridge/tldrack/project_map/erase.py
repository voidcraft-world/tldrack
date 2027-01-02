"""Erase one text of a project for good, in every version of everything that says it.

TWO STEPS, AND NO UNDO. `preview_erase` finds the words of one chosen field wherever the project has them: each earlier version, each other
record, goal, reading, approved text and feature name. `erase_text` takes the `key` of that preview, looks at everything again and goes on
only when it finds the same places. What came or went in between is `stale_rev`, and the operator reads the new preview first. The
same press again is answered with what it did.

WHAT IS TAKEN. The chosen thing goes with all its versions and its copies, which are what the bridge read of the same source (`_own`): half of
one fact would bring the other half back. Any OTHER THING that holds the same words is the operator's to take or to leave out, for a common
phrase can be anywhere. One that is left out keeps every byte. When it has the whole text, the words are then only hidden later where they were
erased. When it has only how the text begins, just that beginning is not looked for later (`erased.py`). One that the preview had no room to list is left out too: nothing is erased unseen.

WHAT STAYS. A marker with the time stands where the words were, so a reason is still a reason, a branch that was closed by it
is still closed, and nothing is counted differently. WHAT THE OPERATOR MADE OF THINGS is kept beside them under a digest, and some of those
digests are made of words: which link was corrected (`hints.py`), which card was shown (`digest.py`), which evidence was dismissed
(`revisit.py`) and what an approval rests on (`proposals.py`). `renamed` has each of them before the erase and after it, worked out by
the functions that made them, and the store puts one in place of the other in the same transaction. One thing is lost: a match that
was only suggested because of the erased words has nothing to show for itself any more.

WHAT IT DOES NOT REACH is said before the press (`left`). The map has copies: the rack's own rows of a run, a step and a decision, the
saved reports, the plans and playbooks, the sessions and what they were given to read, git and each backup of the disk are their
owners' to change. They cannot bring the text back to the map, but for a plain first line or sentence of it, which is no rule for later. A cut copy is found by how the text begins (`erased.py`), wherever it was cut. A PART
that somebody quotes alone, or a copy that was cut in its first few words, is another text, and so the preview says that one can be there. A path and a path pattern are the names of files, and the name of the project has its
own setting. Whoever has the file of the map can also test whether a guess is the text, and cannot read it there.

A PROJECT THAT IS OFF or that moved is not read at all, and a preview reads, so neither op answers then. A store that is full can erase.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, TypedDict, cast

from tldrack.findings import compact_json
from tldrack.lessons.evidence import select
from tldrack.project_map import digest, followup, hints, near, proposals, revisit, wire
from tldrack.project_map.access import NO_REF
from tldrack.project_map.coverage import KIND as READINGS
from tldrack.project_map.erased import TEXT_FIELDS, Cover, Erasure, erasure_of, forms_in, is_erased
from tldrack.project_map.features import rules_of
from tldrack.project_map.goals import roadmap_of
from tldrack.project_map.ops import MapCall
from tldrack.project_map.run_sources import cleaned, shown_line
from tldrack.project_map.store import Erasable, Erased, MapMoved, MapRefused, MapView, in_batches

#: Places that one preview lists, and other things. `more` counts the rest of the places. A thing that is not listed is not erased.
MAP_ERASE_PLACES_MAX = 500
MAP_ERASE_THINGS_MAX = 200
#: What the erase does not reach. Whether the first three have the words is looked up. Nobody can say it of the others.
MAP_ERASE_LEFT = ("label", "paths", "runs", "reports", "plans", "playbooks", "sessions", "git", "backups", "parts", "guesses")
KIND = "erase"
NO_TEXT = "nothing is written there"
IS_ERASED = "that is erased already"
NOT_SHOWN = "the preview has no such other thing"
MOVED = "the map changed since that preview: read it again before you erase"
_TRIES = 3
#: Where a field of a source or a record is, when it is not at the top.
_WITHIN: Mapping[str, tuple[tuple[str, ...], ...]] = {
    "reason": (("abandoned",),),
    "conditions": (("scope",),),
    "how": (("card",),),
    "decision": (("card", "next"),),
    "changes": (("card", "next"),),
    "unless": (("card", "next"),),
}


class Chosen(TypedDict):
    """One text. `rev` is the revision of the project that it is read at, or the version of a feature, and null is now. `part` is a case or an
    exclusion of a goal, or an outcome of an approved text."""

    ref: str
    part: str | None
    rev: int | None
    field: str


class Place(TypedDict):
    """One field with the words in it, in one version. `features`: `rev` is a version of the features."""

    ref: str
    rev: int
    at: int
    field: str
    features: bool


class Thing(TypedDict):
    """One thing with the words in it. `own`: it is the chosen one or a copy of it, and always goes. `whole`: it has the whole text, and not only how
    it begins. `places`: how many fields have them."""

    ref: str
    title: str | None
    own: bool
    whole: bool
    places: int


class Left(TypedDict):
    place: str
    has: bool | None


@dataclass(frozen=True)
class Previewed:
    """`places` is of each thing with the words, the chosen one and its copies (`own`) first. `others` are those that can be taken."""

    text: str
    erasure: Erasure
    held: Erasable
    own: frozenset[str]
    texts: Mapping[str, Collection[str]]
    counts: Mapping[str, int]
    key: str

    def has_whole(self, ref: str) -> bool:
        return any(forms_in(text, self.erasure)[0] for text in self.texts[ref])

    @property
    def others(self) -> list[str]:
        return [ref for ref in self.counts if ref not in self.own][:MAP_ERASE_THINGS_MAX]

    @property
    def listed(self) -> list[str]:
        return [*(ref for ref in self.counts if ref in self.own), *self.others]

    @property
    def places(self) -> Iterator[Place]:
        for row in self.held.found:
            for change in row.changes:
                yield {"ref": change.ref, "rev": row.rev, "at": row.at, "field": change.field, "features": row.version}

    def taking(self, others: Iterable[str] | None) -> Erasure:
        """The erase that takes these other things, or all that are listed."""
        taken = self.own | set(self.others if others is None else others)
        read_from = {
            ref for row in self.held.found if not taken.isdisjoint(each.ref for each in row.changes) for ref in row.rests
        }
        left = self.counts.keys() - taken
        return self.erasure.of(taken | read_from, left, (said for ref in left for said in self.texts[ref]))


def preview(call: MapCall, chosen: Chosen) -> Previewed:
    """What an erase of this text would reach now. It changes nothing and opens no run."""
    store, project = call.rack.store, call.project.id
    text = chosen_text(call, chosen)
    salt, at = store.salt_of(project), int(store.clock())
    held = store.having(project, replace(erasure_of(text, number=1, at=at, salt=salt), everywhere=True))
    counts: dict[str, int] = {}
    texts: dict[str, set[str]] = {}
    for row in reversed(held.found):  # what was said last first
        for change in row.changes:
            counts[change.ref] = counts.get(change.ref, 0) + 1
            texts.setdefault(change.ref, set()).add(change.text)
    places = [[row.rev, row.version, [[change.ref, change.field] for change in row.changes]] for row in held.found]
    erasure = erasure_of(text, number=held.state[2] + 1, at=at, salt=salt)
    return Previewed(
        *(text, erasure, held, _own(call, chosen, held), texts, counts),
        key=proposals._digest([project, dict(chosen), text, places]),
    )


def _own(call: MapCall, chosen: Chosen, held: Erasable) -> frozenset[str]:
    """The chosen thing, and what the bridge read of the same source (module note)."""
    ref, part = chosen["ref"], chosen["part"]
    own = {part if part is not None and part.startswith("case-") else ref}
    if ref.startswith("goal-") and part is None and chosen["field"] == "reason":
        view = call.rack.store.read_as_of(call.project.id, rev=chosen["rev"])
        said_at = roadmap_of(view.own("goals")).goals[ref]["rev"]  # the reason of a change is there once for all its goals
        own = {
            change.ref
            for row in held.found
            if row.rev == said_at and not row.version
            for change in row.changes
            if change.field == "reason"
        }
    sources = {ref} if ref.startswith("src-") else {each for row in held.found if row.subject in own for each in row.rests}
    return frozenset(own | sources | {row.subject for row in held.found if not sources.isdisjoint(row.rests)})


def things(call: MapCall, now: Previewed) -> list[Thing]:
    refs = now.listed
    titles = _titles(call, refs)
    return [
        {"ref": ref, "title": titles.get(ref), "own": ref in now.own, "whole": now.has_whole(ref), "places": now.counts[ref]}
        for ref in refs
    ]


def _titles(call: MapCall, refs: Sequence[str]) -> dict[str, str]:
    """What each of them is called now, so that the operator knows what it is. An edge has no name."""
    store, project = call.rack.store, call.project.id
    view = store.read_as_of(project)
    named: dict[str, str | None] = {
        ref: item["title"] for part in in_batches(refs, 100) for ref, item in view.items(part).items()
    }
    for goal in roadmap_of(view.own("goals")).goals.values():
        named |= {goal["id"]: goal["title"]} | {case["id"]: case["title"] for case in goal["cases"]}
    named |= {each["id"]: each["name"] for each in rules_of(store, project)[0].features}
    for each in view.own(proposals.KIND):
        if each.said["says"] is not None:
            named[each.said["proposal"]] = each.said["says"]["question"]
    return {ref: shown_line(title, ref) for ref in refs if (title := named.get(ref)) is not None}


def chosen_text(call: MapCall, chosen: Chosen) -> str:
    ref, rev, name = chosen["ref"], chosen["rev"], chosen["field"]
    if ref.startswith("feature-"):
        features = rules_of(call.rack.store, call.project.id, rev)[0].features
        item: Any = next((each for each in features if each["id"] == ref), None)
    else:
        item = _said(call.rack.store.read_as_of(call.project.id, rev=rev), ref, chosen["part"])
    if item is None:
        raise MapRefused("unknown_ref", NO_REF)
    text = text_in(item, name)
    if text is None:
        raise MapRefused("unknown_ref", NO_TEXT)
    if is_erased(text):
        raise MapRefused("bad_transition", IS_ERASED)
    return text


def text_in(item: Mapping[str, Any], name: str) -> str | None:
    """What one version of a thing, or of a part of it, says in a field."""
    text = item.get(name)
    for way in _WITHIN.get(name, ()) if text is None else ():
        found: Any = item
        for step in way:
            found = (found or {}).get(step)
        text = (found or {}).get(name)
    return text if isinstance(text, str) and name in TEXT_FIELDS else None


def _said(view: MapView, ref: str, part: str | None) -> Mapping[str, Any] | None:
    """What a view has of a thing, or of a part of it."""
    kind = ref.partition("-")[0]
    if kind == "goal":
        goal = roadmap_of(view.own("goals")).goals.get(ref)
        if goal is None or part is None:
            return goal
        cases: list[Any] = [case for case in goal["cases"] if case["id"] == part]
        return cases[0] if cases else _at(goal["exclusions"], part, "exclusion")
    if kind == "case":
        return next((each.said for each in reversed(view.own(READINGS)) if each.said["case"] == ref), None)
    if kind == "proposal":
        said = next((each.said["says"] for each in reversed(view.own(proposals.KIND)) if each.said["proposal"] == ref), None)
        return said if said is None or part is None else _at(said["outcomes"], part, "outcome")
    if part is not None:
        return None
    if kind == "edge":
        return next((item for item in view.current() if item["id"] == ref), None)
    return cast("Mapping[str, Any] | None", view.items([ref]).get(ref))


def _at(parts: list[Any], part: str, kind: str) -> Mapping[str, Any] | None:
    named, _, place = part.partition("-")
    return parts[int(place)] if named == kind and int(place) < len(parts) else None


# ── What it does not reach ────────────────────────────────────────────────────────────────────────────────────────


def left_by(call: MapCall, erasure: Erasure) -> list[Left]:
    """Each place that keeps what it has (module note), with whether it has the words when that can be looked up here."""
    cover = Cover((replace(erasure, everywhere=True),))

    def has(texts: Iterable[str | None]) -> bool:
        said = (cleaned(text) for text in texts if text is not None)  # as the map has it, with no secret
        return any(cover.text(text) != text for text in said)

    known: dict[str, Callable[[], bool]] = {
        "label": lambda: has([call.project.label]),
        "paths": lambda: has(_paths(call)),
        "runs": lambda: has(_of_the_rack(call)),
    }
    return [{"place": place, "has": known[place]() if place in known else None} for place in MAP_ERASE_LEFT]


def _paths(call: MapCall) -> Iterator[str]:
    store, project = call.rack.store, call.project.id
    for item in store.read_as_of(project).current():
        yield from (item.get("scope") or {}).get("paths", ())
        if "path" in item.get("locator", {}):
            yield item["locator"]["path"]
    rules, _latest = rules_of(store, project)
    for feature in rules.features:
        yield from feature["globs"]
    yield from (each["path"] for each in rules.overrides if each["path"] is not None)


def _of_the_rack(call: MapCall) -> Iterator[str | None]:
    """What the rack's own rows of the project's runs have: the map reads its titles and answers from there."""
    runs = compact_json([run.id for run in call.rack.index.runs_of(call.project.id)])
    asked = {"lead_runs": ("id", "title"), "lead_steps": ("run_id", "title"), "decisions": ("run_id", "title, detail, answer")}
    with call.rack.runs.db.read() as conn:
        for table, (key, columns) in asked.items():
            for row in select(conn, f"SELECT {columns} FROM {table} WHERE {key} IN (SELECT value FROM json_each(?))", runs):
                yield from tuple(row)


# ── The erase ─────────────────────────────────────────────────────────────────────────────────────────────────────


def erase_text(call: MapCall, chosen: Chosen, others: Sequence[str] | None, *, key: str, press: str, asked: str) -> Erased:
    """Erase what the preview with this `key` showed, with these of the other things, or all of them (module note). `asked` is the digest of the whole request."""
    store, project = call.rack.store, call.project.id
    for _ in range(_TRIES):
        before = store.erased_by(project, press, asked)
        if before is not None:
            return before
        try:
            now = preview(call, chosen)
        except MapRefused as refused:
            if refused.code not in ("unknown_ref", "bad_transition"):
                raise
            raise _stale(0) from None  # another tab erased it
        if now.key != key:
            raise _stale(sum(1 for _ in now.places))
        if not set(others or ()) <= set(now.others):
            raise MapRefused("unknown_ref", NOT_SHOWN)
        erasure = now.taking(others)
        names = renamed(call, erasure, now.held)
        call.check_on()
        try:
            return store.erase_text(project, erasure, press=press, asked=asked, held=now.held, renamed=names)
        except MapMoved:
            continue
    raise _stale(None)


def _stale(places: int | None) -> MapRefused:
    return MapRefused("stale_rev", MOVED, {"kind": KIND, "places": places})


def renamed(call: MapCall, erasure: Erasure, held: Erasable) -> dict[str, str]:
    """Every digest that the project keeps and that was made of these words, with the one that it has once they are erased."""
    after = replace(call, rack=replace(call.rack, store=call.rack.store.as_if(erasure)))
    pairs = (
        *_links(call, erasure),
        *_cards(call, after),
        *_evidence(call, after, held),
        *_approvals(call, after, erasure),
    )
    return {one.removeprefix("sha256:"): other.removeprefix("sha256:") for one, other in pairs if one != other}


def _links(call: MapCall, erasure: Erasure) -> Iterator[tuple[str, str]]:
    """The names of the corrected links that have a title with the words in them. A link that has none is not worked out: each one costs a
    look at all records."""
    with call.rack.store.db.read() as conn:
        rows = [
            tuple(row)
            for row in select(conn, "SELECT DISTINCT from_id, to_id FROM map_link_events WHERE project = ?", call.project.id)
        ]
    if not rows:
        return
    loaded, cover = hints._load(call), Cover((erasure,))
    titled = {ref: cover.item(item, (ref,)) for ref, item in loaded.items.items()}
    changed = {ref for ref, item in loaded.items.items() if titled[ref]["title"] != item["title"]}
    resting = {ref for ref, item in loaded.items.items() if ref in changed or not changed.isdisjoint(near._cites(item))}
    resting |= {
        edge[end] for edge in loaded.edges.values() if not changed.isdisjoint(edge["evidence"]) for end in ("from_id", "to_id")
    }
    for record in sorted({ref for row in rows if not resting.isdisjoint(row) for ref in row} & loaded.terms.keys()):
        for one, other in zip(hints._links(loaded, record), hints._links(loaded, record, titled), strict=True):
            yield one["link"], other["link"]


def _cards(call: MapCall, after: MapCall) -> Iterator[tuple[str, str]]:
    """What a card that was shown or seen was worth reading for."""
    project = call.project.id
    with call.rack.store.db.read() as conn:
        rows = select(conn, "SELECT DISTINCT card FROM map_digest_receipts WHERE project = ?", project)
    cards = sorted(row["card"] for row in rows if wire.node_kind(row["card"]) == "result")
    if not cards:
        return
    was, then = (digest.worth_of(each.rack.store.read_as_of(project), cards) for each in (call, after))
    grounds = {worth.card["id"]: worth.grounds for worth in then}
    for worth in was:
        for one, other in zip(worth.grounds, grounds.get(worth.card["id"], ()), strict=False):
            yield one.outcome, other.outcome


def _evidence(call: MapCall, after: MapCall, held: Erasable) -> Iterator[tuple[str, str]]:
    """The names of each result that says the words, as a notice has them, and of each notice that was shown for one."""
    project = call.project.id
    was, then = (each.rack.store.read_as_of(project) for each in (call, after))
    dismissed = [change.said for change in was.own(revisit.KIND)]
    with call.rack.store.db.read() as conn:
        shown = select(conn, "SELECT DISTINCT card FROM map_digest_receipts WHERE project = ?", project)
    branches = {row["card"] for row in shown} | {ref for said in dismissed for ref in said["branches"]}
    if not branches:
        return
    against = {each.said["case"] for each in was.own(READINGS)} | branches
    against |= {item["to_id"] for item in was.current() if item.get("relation") == "contradicts"}
    touched = {(row.subject, row.rev) for row in held.found if row.subject.startswith("result-")}
    for ref, rev in sorted(touched):
        (one, *_), _before = was.history(ref, limit=1, before=rev + 1)
        (other, *_), _before = then.history(ref, limit=1, before=rev + 1)
        for before, renamed in zip(revisit.names_of(one, against), revisit.names_of(other, against), strict=True):
            yield before, renamed
            for branch in branches:
                yield revisit.outcome_of(branch, before), revisit.outcome_of(branch, renamed)


def _approvals(call: MapCall, after: MapCall, erasure: Erasure) -> Iterator[tuple[str, str]]:
    """What each approved text rests on, when that still is what it was approved on."""
    kept = followup.approvals_of(call.rack.store.read_as_of(call.project.id))
    if not kept:
        return
    cover = Cover((erasure,))
    was = proposals.rechecked(call, kept)
    then = proposals.rechecked(after, [cover.item(each, (each["proposal"],)) for each in kept])
    for (one, before), (other, since) in zip(was, then, strict=True):
        if before is None or since is None:
            continue
        for proof, renamed in zip(before.evidence, since.evidence, strict=False):
            yield proof["digest"], renamed["digest"]
        if one["says"] is not None and other["says"] is not None:
            yield before.key(one["says"]["text"]), since.key(other["says"]["text"])
