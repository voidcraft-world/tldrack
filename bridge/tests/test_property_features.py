"""Property tests for the tree of features (`project_map/features.py`): whatever the operator does to a list, what is kept is a tree, and no
feature ever gets another id or another place. And for what is counted in such a tree (`direction.py`): a branch has each record once.

Each run of the first is a list of saves, and each save some edits of the list that there is: add, move, rename, reorder, remove and bring back. What
should come of it is worked out here in another way than the store does it: `graphlib` finds the loops. A branch is recounted from the
records themselves, by walking down from it. Every name is invented.

The profiles and the seed: tests/conftest.py § property tests.
"""

import itertools
import tempfile
from dataclasses import replace
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st
from test_map_direction import NAMES, NOW, Book, day, feature, rules_for, worked_out
from test_map_features import new, under
from test_map_store import World, make_repository

from tldrack.project_map import wire
from tldrack.project_map.features import FeatureRules, commit_rules, rules_of, slots_of
from tldrack.project_map.store import MapRefused

#: Which feature, which other one, and which older version: each is taken modulo what there is.
PICK = st.integers(0, 11)
EDIT = st.tuples(st.sampled_from(("add", "move", "move", "rename", "reorder", "remove", "remove", "back", "older")), PICK, PICK)
SAVES = st.lists(st.lists(EDIT, min_size=1, max_size=4), min_size=1, max_size=8)
#: The list that the first save makes: each feature goes under one before it, or to the top. Edits of an empty list seldom make a loop.
START = st.lists(PICK, min_size=3, max_size=7)


@pytest.fixture(scope="module")
def repository(tmp_path_factory):
    return make_repository(tmp_path_factory.mktemp("property") / "boats")


def edited(wanted, edits, past, names):
    """The list after these edits, as a page that keeps every parent it was given would send it."""
    wanted = list(wanted)
    for what, one, other in edits:
        at = one % len(wanted) if wanted else None
        if what == "older":
            wanted = list(past[one % len(past)])
        elif what == "add":
            parent = [None, *(each["id"] for each in wanted)][other % (len(wanted) + 1)]
            number = next(n for n in itertools.count(1) if all(each["id"] != f"new-{n}" for each in wanted))
            wanted.insert(one % (len(wanted) + 1), new(number, next(names), parent=parent))
        elif what == "back":
            gone = [each for version in past for each in version if each["id"] not in {held["id"] for held in wanted}]
            if gone:
                back = gone[one % len(gone)]
                wanted.append({**back, "name": next(names)})
        elif at is None:
            continue
        elif what == "move":
            wanted[at] = under(wanted[at], [None, *(each["id"] for each in wanted)][other % (len(wanted) + 1)])
        elif what == "rename":
            wanted[at] = {**wanted[at], "name": next(names)}
        elif what == "reorder":
            wanted.insert(other % len(wanted), wanted.pop(at))
        else:
            wanted.pop(at)
    return wanted


def expected(wanted, now):
    """The parent that each feature of the list should get, or None: the list should be refused."""
    stays, was = {each["id"] for each in wanted}, {each["id"]: each.get("parent") for each in now}
    found = {}
    for each in wanted:
        parent = each.get("parent")
        if parent is not None and parent not in stays:
            if was.get(each["id"]) != parent:
                return None
            while parent is not None and parent not in stays:
                parent = was[parent]
        found[each["id"]] = parent
    try:
        TopologicalSorter({child: [parent] for child, parent in found.items() if parent is not None}).prepare()
    except CycleError:
        return None
    return found


@given(start=START, saves=SAVES)
def test_what_is_kept_is_always_a_tree_and_no_feature_changes_its_id_or_its_place(repository, start, saves):
    with tempfile.TemporaryDirectory() as root:
        world = World(Path(root))
        world.serve(repository)
        store = world.store()
        project = store.enroll_project(str(repository), "Paper boats").id
        names = (f"Fold {n}" for n in itertools.count(1))
        past, places = [()], {}
        # A new feature goes in at the end, which is its own number.
        planted = [("add", at, parent) for at, parent in enumerate(start)]
        for number, edits in enumerate([planted, *saves]):
            now, latest = rules_of(store, project)
            wanted = edited(now.features, edits, past, names)
            parents = expected(wanted, now.features)
            asked = FeatureRules(features=tuple(wanted))
            press = f"press-{number:04}"
            if parents is None:
                with pytest.raises(MapRefused) as refused:
                    commit_rules(store, project, asked, if_version=latest, press=press, asked=wanted)
                assert refused.value.code == "invalid"
                assert rules_of(store, project) == (now, latest)
                assert slots_of(store, project) == places
                continue
            kept, _replayed = commit_rules(store, project, asked, if_version=latest, press=press, asked=wanted)
            assert rules_of(store, project)[0] == kept
            ids = {sent["id"]: made["id"] for sent, made in zip(wanted, kept.features, strict=True)}
            assert {each["id"]: each.get("parent") for each in kept.features} == {
                ids[child]: parent and ids[parent] for child, parent in parents.items()
            }
            assert [each["name"] for each in kept.features] == [each["name"] for each in wanted]
            assert all(made == sent for sent, made in ids.items() if not sent.startswith("new-"))
            slots = slots_of(store, project)
            assert places.items() <= slots.items()
            assert sorted(slots.values()) == list(range(1, len(slots) + 1))
            places = slots
            past.append(kept.features)


#: What was done: its kind, the features that it is in, and the day. None: nobody knows when, and it does not count.
WORK = st.tuples(
    st.sampled_from(("merge", "pull", "report")),
    st.sets(st.sampled_from(NAMES), max_size=4),
    st.one_of(st.none(), st.integers(60, 99)),
    st.booleans(),
)
COUNTED = {"merge": "changes", "report": "experiments"}


@given(
    parents=st.lists(PICK, min_size=len(NAMES), max_size=len(NAMES)),
    order=st.permutations(range(len(NAMES))),
    work=st.lists(WORK, max_size=12),
    cutoff=st.sampled_from((NOW, day(85))),
    indexed=st.booleans(),
)
def test_a_branch_has_every_record_in_it_once_however_its_features_are_ordered(parents, order, work, cutoff, indexed):
    above = {name: [None, *NAMES[:at]][pick % (at + 1)] for at, (name, pick) in enumerate(zip(NAMES, parents, strict=True))}
    book = Book("prj-0a0a0a0a0a0a")
    done = []
    for number, (kind, where, at, cut) in enumerate(work, 1):
        paths, when = [f"{name}/{number}" for name in sorted(where)], None if at is None else day(at)
        if kind == "merge":
            book.merge(f"S{number}", *paths, at=when)
        elif kind == "pull":
            book.pull(number, *paths, at=when)
        else:
            book.report(f"S{number}", at=when)
            book.rows[-1] = replace(book.rows[-1], paths=tuple(paths))
        if cut:
            book.rows[-1] = replace(book.rows[-1], coverage=wire.Coverage(state="partial", reason="limit"))
        if when is None or when <= cutoff:
            done.append((number, kind, where, when, cut))
    known = indexed or any(kind == "pull" for kind, *_rest in work)
    if not indexed:
        book.coverage["pr"] = wire.Coverage(state="unavailable", reason="off")

    def reply(places):
        flat = rules_for()
        listed = tuple(under(flat.features[at], above[NAMES[at]] and feature(above[NAMES[at]])) for at in places)
        return worked_out(book.mapped(FeatureRules(1, day(1), listed), cutoff=cutoff))

    def within(name):
        """The names of a branch, found by going down."""
        return {name}.union(*(within(child) for child in NAMES if above[child] == name))

    def recount(names):
        """Both windows, then what does not count, and whether anything of it was cut. Each piece of work has one number."""
        held = [each for each in done if each[2] & names]
        windows = []
        for start, end in ((cutoff - 14 * 86_400, cutoff), (cutoff - 28 * 86_400, cutoff - 14 * 86_400)):
            of = {(number, kind) for number, kind, _where, when, _cut in held if when is not None and start < when <= end}
            sizes = {what: sum(kind == each for _number, kind in of) for each, what in COUNTED.items()}
            merges = sum(kind == "pull" for _number, kind in of)
            windows.append({**sizes, "unproven_merges": merges if known else None})
        return [*windows, sum(when is None or kind == "pull" for _n, kind, _w, when, _c in held), any(each[4] for each in held)]

    def said(row):
        cells = [{name: row[window][name] for name in (*COUNTED.values(), "unproven_merges")} for window in ("current", "prior")]
        return [*cells, row["exceptions"], row["partial"]]

    found = reply(range(len(NAMES)))
    for row in found["features"]:
        name = row["name"].lower()
        assert said(row) == recount({name})
        assert said(row["own_and_below"]) == recount(within(name))
        for window in ("current", "prior"):
            assert all(row["own_and_below"][window][each] <= number for each, number in found["totals"][window].items())
    mixed = reply(order)
    assert sorted(mixed["features"], key=lambda row: row["id"]) == found["features"]
    assert (mixed["totals"], mixed["breadth"], mixed["unassigned"]) == (found["totals"], found["breadth"], found["unassigned"])
