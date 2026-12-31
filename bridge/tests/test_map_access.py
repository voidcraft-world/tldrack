"""What of a project one selection shows (`tldrack/project_map/access.py` `visible_records`), asked of a real store. Each page is held to the
wire. What a real run comes to, and who may ask, is `test_map_routes.py`'s."""

import itertools

import pytest
from test_map_store import World, edge, idea, make_repository, pin, read, refusal, result, source

from tldrack.project_map import access, wire
from tldrack.project_map.access import visible_records
from tldrack.project_map.store import in_batches
from tldrack.project_map.tree import decision_tree

RUN, OTHER = "R0101-ab12", "R0202-cd34"


@pytest.fixture
def world(tmp_path):
    world = World(tmp_path)
    world.serve(make_repository(tmp_path / "boats"))
    return world


@pytest.fixture
def store(world):
    return world.store()


@pytest.fixture
def boats(world, store):
    return store.enroll_project(str(world.root / "boats"), "Paper boats").id


def a_run(project, run, *steps):
    """The events of a run with a report and a result for each of `steps`, and the results' ids."""
    whole = source(project, {"kind": "run", "run": run})
    said, results = [read("source", whole)], []
    for step in steps:
        work = source(project, {"kind": "step", "run": run, "step": step})
        report = source(project, {"kind": "report", "run": run, "step": step})
        made = result(f"{run} {step}", report["id"], id=f"result-{len(results) + (1 if run == RUN else 100):012x}")
        said += [read("source", work), read("source", report), read("result", made)]
        said += [read("edge", edge("part_of", work["id"], whole["id"])), read("edge", edge("part_of", report["id"], work["id"]))]
        results.append(made["id"])
    return said, whole["id"], results


def shown(view, ref, *, limit=wire.MAP_PAGE_MAX, before=None):
    """What `ref` shows, held to the wire as the reply that it makes."""
    seen = visible_records(view, ref, limit=limit, before=before)
    reply = {
        "project": view.project,
        "selection": {"project": view.project["id"], "ref": ref, "known_at": view.known_at},
        "rev": view.rev,
        "read_at": view.read_at,
        "records": seen.records,
        "sources": seen.sources,
        "edges": seen.edges,
        "absent": seen.absent,
        "coverage": [{"kind": kind, "state": "partial", "reason": "limit"} for kind in wire.MAP_SOURCE_KINDS],
        "next_before": seen.next_before,
    }
    return seen, wire.check_select_reply(reply)


def titles(seen):
    return [record["title"] for record in seen.records]


def test_any_thing_of_a_run_shows_that_whole_run_and_no_other(store, boats):
    ours, whole, (first, second) = a_run(boats, RUN, "S1", "S2")
    theirs, _their_whole, _ = a_run(boats, OTHER, "S1")
    store.append_events(boats, [*ours, *theirs])
    view = store.read_as_of(boats)
    report = wire.source_id(boats, {"kind": "report", "run": RUN, "step": "S1"})
    for ref in (whole, report, first, second):
        seen, _reply = shown(view, ref)
        assert titles(seen) == [f"{RUN} S2", f"{RUN} S1"]
        assert {each["locator"]["run"] for each in seen.sources} == {RUN}
        assert (seen.absent, seen.cut) == ([], False)


def test_a_link_into_another_run_brings_its_record_and_not_the_rest_of_it(store, boats):
    ours, whole, (first,) = a_run(boats, RUN, "S1")
    theirs, _their_whole, (linked, _rest) = a_run(boats, OTHER, "S1", "S2")
    store.append_events(boats, [*ours, *theirs, read("edge", edge("follows", first, linked))])
    seen, _reply = shown(store.read_as_of(boats), whole)
    assert set(titles(seen)) == {f"{RUN} S1", f"{OTHER} S1"}
    kinds = {each["locator"]["kind"] for each in seen.sources if each["locator"]["run"] == OTHER}
    assert kinds == {"report"}, "what the record rests on is shown, and leads no further"


def test_links_that_go_round_end_and_an_idea_is_found_from_what_it_came_of(store, boats):
    ours, whole, (first, second) = a_run(boats, RUN, "S1", "S2")
    store.append_events(
        boats, [*ours, read("edge", edge("follows", first, second)), read("edge", edge("follows", second, first))]
    )
    asked = store.append_event(boats, pin(idea("Would wax help?", origin=whole), press="press-0001")).item["id"]
    further = store.append_event(boats, pin(idea("Or oil?", evidence=[asked]), press="press-0002")).item["id"]
    seen, reply = shown(store.read_as_of(boats), whole)
    assert titles(seen) == ["Or oil?", "Would wax help?", f"{RUN} S2", f"{RUN} S1"]
    back, _reply = shown(store.read_as_of(boats), further)
    assert titles(back) == titles(seen), "and the run is found from the idea"
    assert {(each["from_id"], each["to_id"]) for each in reply["edges"]} >= {(first, second), (second, first)}


def test_the_tree_takes_the_page_that_is_served(store, boats):
    ours, _whole, (first, second) = a_run(boats, RUN, "S1", "S2")
    store.append_events(boats, [*ours, read("edge", edge("follows", second, first))])
    _seen, reply = shown(store.read_as_of(boats), second)
    tree = decision_tree(reply)
    assert tree is not None and {record["id"] for record in tree.center} == {first, second}


def test_the_past_and_what_a_later_page_has_are_never_followed(world, store, boats):
    ours, whole, (first,) = a_run(boats, RUN, "S1")
    store.append_events(boats, ours)
    known_at = int(world.now)
    world.now += 60
    store.append_event(boats, pin(idea("Would wax help?", evidence=[first])))
    past, _reply = shown(store.read_as_of(boats, known_at=known_at), whole)
    assert titles(past) == [f"{RUN} S1"]
    now, _reply = shown(store.read_as_of(boats), whole, limit=1)
    assert (titles(now), now.absent) == (["Would wax help?"], [{"id": first, "state": "elsewhere", "reason": None}])
    rest, _reply = shown(store.read_as_of(boats), whole, limit=1, before=now.next_before)
    assert (titles(rest), rest.next_before) == ([f"{RUN} S1"], None)


def test_the_whole_project_is_paged_with_what_each_page_rests_on(store, boats):
    ours, _whole, _ = a_run(boats, RUN, "S1")
    theirs, _their_whole, _ = a_run(boats, OTHER, "S1")
    store.append_events(boats, [*ours, *theirs])
    view = store.read_as_of(boats)
    first, _reply = shown(view, None, limit=1)
    assert titles(first) == [f"{OTHER} S1"] and [each["locator"]["run"] for each in first.sources] == [OTHER]
    rest, _reply = shown(view, None, limit=1, before=first.next_before)
    assert (titles(rest), rest.next_before) == ([f"{RUN} S1"], None)


def test_a_selection_that_is_too_large_is_cut_and_says_so(store, boats, monkeypatch):
    ours, whole, _ = a_run(boats, RUN, *(f"S{place}" for place in range(1, 41)))
    for part in in_batches(ours):
        store.append_events(boats, part)
    monkeypatch.setattr(access, "MAP_REPLY_MAX", 60)
    seen, _reply = shown(store.read_as_of(boats), whole)
    assert seen.cut and len(seen.records) + len(seen.sources) <= 60 and len(seen.absent) <= 60


def test_a_page_that_names_more_than_a_reply_can_hold_says_so_or_leaves_the_links_out(store, boats, monkeypatch):
    ours, _whole, results = a_run(boats, RUN, *(f"S{place}" for place in range(1, 13)))
    links = [read("edge", edge("follows", results[-1], each)) for each in results[:-1]]
    store.append_events(boats, [*ours, *links])
    view = store.read_as_of(boats)
    monkeypatch.setattr(access, "MAP_REPLY_MAX", 5)
    seen, _reply = shown(view, None, limit=1)
    assert seen.cut and len(seen.absent) <= 5 and len(seen.edges) < len(links)
    store.append_event(boats, pin(idea("All of them?", evidence=results[:8])))
    assert refusal(visible_records, store.read_as_of(boats), None, limit=1, before=None).code == "full"


def test_what_is_not_there_is_unknown(store, boats):
    view = store.read_as_of(boats)
    for ref in ("src-" + "0" * 16, "result-" + "0" * 12, "decision-" + "0" * 12, "idea-" + "0" * 12):
        assert refusal(visible_records, view, ref, limit=1, before=None).code == "unknown_ref"
    assert list(itertools.chain(*in_batches(range(5), 2))) == list(range(5))
