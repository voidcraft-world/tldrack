"""Property tests for the tree of features (`project_map/features.py`): whatever the operator does to a list, what is kept is a tree, and no
feature ever gets another id or another place.

Each run is a list of saves, and each save some edits of the list that there is: add, move, rename, reorder, remove and bring back. What
should come of it is worked out here in another way than the store does it: `graphlib` finds the loops. Every name is invented.

The profiles and the seed: tests/conftest.py § property tests.
"""

import itertools
import tempfile
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st
from test_map_features import new, under
from test_map_store import World, make_repository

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
