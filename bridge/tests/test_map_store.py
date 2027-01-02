"""The project map's store (`tldrack/project_map/store.py`) and what binds a project to its repository (`scope.py`).

The repositories are real ones that git makes. Every name in them is invented."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing

import pytest

from tldrack import rack_db
from tldrack.project_map import store as store_module
from tldrack.project_map import wire
from tldrack.project_map.scope import ScopeRefused, repository_at
from tldrack.project_map.store import MapEvent, MapRefused, MapStore
from tldrack.rack_db import RackDb

OPERATOR = {"kind": "operator"}
BRIDGE = {"kind": "bridge"}
SESSION = {"kind": "session", "lineage": "01234567-89ab-4cde-8f01-23456789abcd", "name": "boats-1"}
OTHER = {**SESSION, "lineage": "11111111-89ab-4cde-8f01-23456789abcd", "name": "boats-2"}
DIGEST = "sha256:" + "a" * 64
SCOPE = {"paths": ["src/fold.py"], "revision": None, "conditions": None}
INDEX = ("map_index", "map_index_cites", "map_index_state")
T0 = 1_797_000_000


def git(*argv, cwd):
    quiet = ("-c", "user.name=t", "-c", "user.email=t", "-c", "protocol.file.allow=always")
    subprocess.run(["git", *quiet, *argv], cwd=cwd, check=True, capture_output=True, timeout=30)


def make_repository(path):
    path.mkdir(parents=True)
    git("init", "-q", "-b", "main", cwd=path)
    git("commit", "-q", "--allow-empty", "-m", "first", cwd=path)
    return path


class World:
    """A rack.sqlite, a clock, and the rows a worktree plugin serves."""

    def __init__(self, root):
        self.root = root
        self.path = root / "rack.sqlite"
        self.now = float(T0)
        self.rows = []
        self.made = 0

    def serve(self, path, key=None):
        self.rows.append({"key": key or f"{path.name}-{len(self.rows):08x}", "path": str(path)})
        return path

    def store(self, **options):
        return MapStore(RackDb(self.path), lambda: self.rows, clock=lambda: self.now, **options)

    def index(self):
        with closing(sqlite3.connect(self.path)) as conn:
            return {name: sorted(conn.execute(f"SELECT * FROM {name}")) for name in INDEX}

    def events(self):
        with closing(sqlite3.connect(self.path)) as conn:
            return conn.execute("SELECT * FROM map_events ORDER BY project, rev").fetchall()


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


def source(project, locator=None, /, **more):
    locator = locator or {"kind": "report", "run": "R0101-ab12", "step": "S1"}
    pinned = {"report": DIGEST, "merge": "b" * 40, "file": "c" * 40}.get(locator["kind"])
    said = {"title": "A report", "revision": pinned, "latest": None, "effective_at": None}
    covered = {"state": "covered", "reason": None}
    return {"id": wire.source_id(project, locator), "locator": locator, **said, "coverage": covered, **more}


def fact(title, **more):
    return {"title": title, "effective_at": None, "scope": None, "reason": None, "revisit": None, "evidence": [], **more}


def result(title="It folds", *evidence, **more):
    proof = {"kind": "report", "digest": DIGEST, "commit": None}
    said = {"kind": "result", "actor": BRIDGE, "proof": proof, "outcome": "It folds in two.", "limits": None}
    return {**fact(title, evidence=list(evidence)), **said, **more}


def idea(title="Would wax help?", **more):
    said = {"kind": "idea", "actor": OPERATOR, "state": "open", "detail": None, "test": None, "owner": None, "origin": None}
    return {**fact(title), **said, **more}


def edge(relation, start, end, **more):
    said = {"relation": relation, "from_id": start, "to_id": end, "standing": "exact", "basis": "stored_id"}
    return {**said, "effective_at": None, "actor": BRIDGE, "reason": None, "evidence": [], **more}


def read(kind, said, **more):
    """What the bridge read off a source."""
    return MapEvent(kind, said, BRIDGE, **more)


def pin(said=None, press="press-0001", **more):
    said = said or idea()
    return MapEvent("idea", said, OPERATOR, press=press, asked=more.pop("asked", "pin"), **more)


def refusal(call, *args, **more):
    with pytest.raises(MapRefused) as refused:
        call(*args, **more)
    return refused.value


def misplaced(call, *args, **more):
    with pytest.raises(ScopeRefused) as refused:
        call(*args, **more)
    return refused.value.reason


def everything_in(view):
    """A view as the reply to `select` that a route could make of it, checked by the wire: nothing in it is refused."""
    records, more = view.records(limit=wire.MAP_PAGE_MAX)
    ids = [record["id"] for record in records]
    cited = [ref for record in records for ref in (*record["evidence"], record.get("origin")) if ref]
    sources = [item for ref, item in view.items(cited).items() if ref.startswith("src-")]
    edges, cut = view.edges(ids + [each["id"] for each in sources])
    assert not cut
    held = {*ids, *(each["id"] for each in sources)}
    ends = [ref for each in edges for ref in (each["from_id"], each["to_id"], *each["evidence"])]
    reply = {
        "project": view.project,
        "selection": {"project": view.project["id"], "ref": None, "known_at": view.known_at},
        "rev": view.rev,
        "read_at": view.read_at,
        "records": records,
        "sources": sources,
        "edges": edges,
        "absent": [{"id": ref, "state": "elsewhere", "reason": None} for ref in dict.fromkeys(ends) if ref not in held],
        "coverage": [{"kind": kind, "state": "covered", "reason": None} for kind in wire.MAP_SOURCE_KINDS],
        "next_before": more,
    }
    return wire.check_select_reply(reply)


def a_line_of_work(world, store, project):
    """A run with a report, a question that it raises and settles, a guess that the operator confirms, and an idea."""
    run = {"kind": "run", "run": "R0101-ab12"}
    step = {"kind": "step", "run": "R0101-ab12", "step": "S1"}
    report = source(project)
    asked = {"kind": "decision", "actor": SESSION, "state": "asked", "detail": "Two folds or three?", "answer": None}
    first = result("Two folds hold", report["id"], id="result-000000000001", scope=SCOPE, reason="Measured twice")
    question = {**fact("How many folds?"), **asked, "id": "decision-000000000001"}
    store.append_events(
        project,
        [
            read("source", source(project, run, title="The run")),
            read("source", source(project, step, title="Its step")),
            read("source", report),
            read("result", first),
            read("decision", question),
            read("edge", edge("part_of", wire.source_id(project, step), wire.source_id(project, run))),
            read("edge", edge("part_of", report["id"], wire.source_id(project, step))),
        ],
    )
    world.now += 100
    guess = edge("settles", first["id"], question["id"], standing="suggested", basis="shared_terms")
    guessed = store.append_event(project, read("edge", guess))
    world.now += 100
    sure = {**guess, "standing": "confirmed", "basis": "operator", "actor": OPERATOR}
    confirmed = MapEvent("edge", sure, OPERATOR, press="press-edge", asked="yes", if_rev=guessed.rev)
    store.append_event(project, confirmed)
    pinned = store.append_event(project, pin(idea(origin=report["id"], evidence=[first["id"]])))
    world.now += 100
    answered = {**question, "state": "answered", "answer": "Two.", "actor": OPERATOR}
    store.append_event(project, read("decision", answered))
    return pinned.item["id"]


def views(store, project):
    newest = store.read_as_of(project).rev
    return [everything_in(store.read_as_of(project, rev=rev)) for rev in range(newest + 1)]


def timeless(replies):
    """Without the time of the look itself. Every `observed_at` stays in."""
    return [{**reply, "read_at": None} for reply in replies]


# ── A view, and the index it is read by ───────────────────────────────────────────────────────────────────────────


def test_the_same_events_give_the_same_view_at_every_revision(world, store, boats):
    a_line_of_work(world, store, boats)
    before, index = views(store, boats), world.index()
    world.now += 9000  # a rebuild is no news: what was learned then stays learned then
    assert [len(view["records"]) for view in before] == [0, 0, 0, 0, 1, 2, 2, 2, 2, 2, 3, 3]
    assert before[-1]["records"][0]["answer"] == "Two."
    assert store.rebuild_index(boats) == len(before) - 1
    assert world.index() == index
    assert timeless(views(store, boats)) == timeless(before)
    assert {record["observed_at"] for record in before[-1]["records"]} == {T0, T0 + 200, T0 + 300}
    with RackDb(world.path).write() as conn:
        for table in INDEX:
            conn.execute(f"DELETE FROM {table}")
    fresh = world.store()  # nobody asked for a rebuild
    assert timeless(views(fresh, boats)) == timeless(before)
    assert world.index() == index


def test_an_index_of_another_version_is_made_again_before_a_read_and_before_a_write(world, store, boats, monkeypatch):
    a_line_of_work(world, store, boats)
    before = views(store, boats)
    monkeypatch.setattr(store_module, "INDEX_VERSION", 2)
    store.append_event(boats, pin(press="press-0002"))
    assert views(store, boats)[:-1] == before
    monkeypatch.setattr(store_module, "INDEX_VERSION", 3)
    assert views(store, boats)[:-1] == before
    assert world.index()["map_index_state"] == [(boats, 3, len(before))]


def test_a_rebuild_whose_process_dies_leaves_the_index_before_it(world, store, boats):
    a_line_of_work(world, store, boats)
    before, index = views(store, boats), world.index()
    dies = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "from tldrack.project_map import store\n"
        "from tldrack.rack_db import RackDb\n"
        "index = store._index\n"
        "def _index(conn, project, rev, *rest):\n"
        "    index(conn, project, rev, *rest)\n"
        "    if rev == 5: os._exit(9)\n"
        "store._index = _index\n"
        "store.MapStore(RackDb(Path(sys.argv[1])), lambda: None).rebuild_index(sys.argv[2])\n"
    )
    ended = subprocess.run([sys.executable, "-c", dies, str(world.path), boats], timeout=60, check=False)
    assert ended.returncode == 9
    assert world.index() == index
    assert views(world.store(), boats) == before


def test_a_time_shows_what_was_known_then(world, store, boats):
    a_line_of_work(world, store, boats)
    known = {at: everything_in(store.read_as_of(boats, known_at=T0 + at)) for at in (-1, 0, 150, 200, 300)}
    assert [view["rev"] for view in known.values()] == [0, 7, 8, 10, 11]
    assert known[150]["edges"][0]["standing"] == "suggested"
    assert [record["state"] for record in known[200]["records"] if record["kind"] == "decision"] == ["asked"]
    assert refusal(store.read_as_of, boats, known_at=T0 + 301).code == "ahead"
    assert refusal(store.read_as_of, boats, rev=12).code == "ahead"


def test_a_clock_that_is_set_back_does_not_turn_the_history_around(world, store, boats):
    store.append_event(boats, pin())
    world.now -= 5000
    second = store.append_event(boats, pin(press="press-0002"))
    assert second.item["observed_at"] == T0
    view = everything_in(store.read_as_of(boats))
    assert (len(view["records"]), view["read_at"]) == (2, T0)


def test_pages_are_of_one_view_whatever_is_said_meanwhile(store, boats):
    for n in range(5):
        store.append_event(boats, pin(idea(f"Idea {n}"), press=f"press-000{n}"))
    view = store.read_as_of(boats)
    first, cursor = view.records(limit=2)
    store.append_event(boats, pin(idea("Later"), press="press-later"))
    second, cursor = store.read_as_of(boats, rev=view.rev).records(limit=2, before=cursor)
    third, end = view.records(limit=2, before=cursor)
    assert [record["title"] for record in first + second + third] == [f"Idea {n}" for n in (4, 3, 2, 1, 0)]
    assert end is None
    for limit in (0, wire.MAP_PAGE_MAX + 1):
        with pytest.raises(ValueError, match="a page"):
            view.records(limit=limit)


def test_a_history_and_who_cites_what(world, store, boats):
    made = a_line_of_work(world, store, boats)
    view = store.read_as_of(boats)
    versions, more = view.history("decision-000000000001")
    assert ([each["state"] for each in versions], more) == (["answered", "asked"], None)
    wire.check_history_reply({"project": view.project, "records": versions, "next_before": more})
    newest, more = view.history("decision-000000000001", limit=1)
    assert more == newest[0]["rev"] == 11
    report = source(boats)["id"]
    assert [each["id"] for each in view.citing(report)[0]] == [made, "result-000000000001"]
    assert view.history(report) == ([], None)
    assert view.items([]) == {} and view.edges([]) == ([], False)
    for many in (view.items, view.edges):
        with pytest.raises(ValueError, match="at most"):
            many([f"idea-{n:012x}" for n in range(wire.MAP_REPLY_MAX + 1)])


# ── What may be said, and how often ───────────────────────────────────────────────────────────────────────────────


def test_a_press_that_was_here_before_stores_nothing(world, store, boats):
    first = store.append_event(boats, pin())
    events = world.events()
    again = world.store().append_event(boats, pin())
    assert (again.item, again.rev, again.replayed) == (first.item, first.rev, True)
    conflict = refusal(store.append_event, boats, pin(asked="another request"))
    assert conflict.code == "press_conflict"
    assert world.events() == events
    # Another producer's press with the same name is another press.
    said = idea(actor=SESSION, state="proposed")
    assert not store.append_event(boats, MapEvent("idea", said, SESSION, press="press-0001", asked="pin")).replayed
    with pytest.raises(wire.MapInvalid, match="press is malformed"):
        store.append_event(boats, pin(press="x"))


def park(kept, press="press-park"):
    """The operator sets an idea aside, at the revision that was read."""

    def said(now):
        after = wire.idea_next(now["state"], "park")
        if after is None:
            raise MapRefused("bad_transition", "it does not apply")
        return {**now, "state": after, "reason": "Too wet"}

    asked = {"idea": kept.item["id"], "decision": "park"}
    return MapEvent("idea", said, OPERATOR, subject=kept.item["id"], if_rev=kept.rev, press=press, asked=asked)


def test_a_decision_is_replayed_though_it_no_longer_applies(store, boats):
    kept = store.append_event(boats, pin())
    parked = store.append_event(boats, park(kept))
    assert (parked.item["state"], parked.rev) == ("parked", 2)
    again = store.append_event(boats, park(kept))
    assert (again.item, again.replayed) == (parked.item, True)
    stale = refusal(store.append_event, boats, park(kept, "press-late"))
    assert (stale.code, stale.current) == ("stale_rev", parked.item)
    assert refusal(store.append_event, boats, park(parked, "press-late")).code == "bad_transition"


def test_one_of_two_writers_at_one_revision_lands(world, store, boats):
    kept = store.append_event(boats, pin())
    gate, ended = threading.Barrier(8), []

    def press(n):
        mine = world.store()
        gate.wait(10)
        try:
            ended.append(mine.append_event(boats, park(kept, f"press-race-{n}")).item["state"])
        except MapRefused as refused:
            ended.append(refused.code)

    threads = [threading.Thread(target=press, args=(n,)) for n in range(1, 9)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert sorted(ended) == ["parked", *["stale_rev"] * 7]
    assert store.read_as_of(boats).rev == 2


def test_what_the_bridge_reads_again_is_new_only_when_it_changed(world, store, boats):
    said = source(boats)
    first = store.append_event(boats, read("source", said))
    world.now += 50
    again = store.append_event(boats, read("source", {**said, "latest": "sha256:" + "b" * 64, "observed_at": 5}))
    assert (again.rev, again.replayed, again.item["observed_at"], again.item["latest"]) == (1, True, T0, None)
    gone = {**said, "coverage": {"state": "missing", "reason": "removed"}, "revision": None}
    changed = store.append_event(boats, read("source", gone))
    assert (changed.rev, changed.replayed, changed.item["observed_at"]) == (2, False, T0 + 50)
    assert first.item["coverage"]["state"] == "covered"


def test_what_the_operator_said_stays_until_the_operator_says_otherwise(world, store, boats):
    a_line_of_work(world, store, boats)
    view = store.read_as_of(boats)
    (confirmed,) = [each for each in view.edges(["result-000000000001"])[0] if each["relation"] == "settles"]
    guess = {**confirmed, "standing": "suggested", "basis": "shared_terms", "actor": BRIDGE}
    kept = store.append_event(boats, read("edge", guess))
    assert (kept.item, kept.replayed) == (confirmed, True)
    assert refusal(store.append_event, boats, read("edge", guess, if_rev=kept.rev)).code == "not_operator"
    taken = {**guess, "basis": "proposed", "actor": SESSION}
    by_session = MapEvent("edge", taken, SESSION, press="press-mine", if_rev=kept.rev)
    assert refusal(store.append_event, boats, by_session).code == "not_operator"
    assert store.read_as_of(boats).rev == view.rev


def test_nobody_but_the_bridge_speaks_for_another(store, boats):
    proposed = idea(actor=SESSION, state="proposed")
    for producer, said in ((SESSION, idea()), (OTHER, proposed), (OPERATOR, proposed)):
        with pytest.raises(wire.MapInvalid) as refused:
            store.append_event(boats, MapEvent("idea", said, producer, press="press-0001"))
        assert refused.value.at == "record.actor"
    with pytest.raises(wire.MapInvalid) as refused:
        store.append_event(boats, MapEvent("source", source(boats), OPERATOR, press="press-0001"))
    assert refused.value.at == "source"
    proven = result("Proven, it says", actor=SESSION, evidence=[])
    with pytest.raises(wire.MapInvalid) as refused:
        store.append_event(boats, read("source", source(boats)))
        store.append_event(boats, MapEvent("result", {**proven, "evidence": [source(boats)["id"]]}, SESSION, press="press-0001"))
    assert refused.value.at == "record.proof"
    renamed = MapEvent("idea", proposed, {**SESSION, "name": "boats-9"}, press="press-0001")
    assert store.append_event(boats, renamed).item["actor"] == SESSION
    for unsaid in (MapEvent("idea", idea(), OPERATOR), pin(subject="idea-000000000001")):
        with pytest.raises(ValueError, match="has its press"):
            store.append_event(boats, unsaid)


def test_a_session_changes_only_what_it_said(world, store, boats):
    a_line_of_work(world, store, boats)
    report = source(boats)["id"]
    claim = result("I did it", report, actor=SESSION, proof={"kind": "claim", "pr": None})
    over = MapEvent("result", claim, SESSION, subject="result-000000000001", if_rev=5, press="press-over")
    first = store.read_as_of(boats).items(["result-000000000001"])["result-000000000001"]
    assert first["rev"] == 4
    assert refusal(store.append_event, boats, over).code == "stale_rev"
    over = MapEvent("result", claim, SESSION, subject=first["id"], if_rev=4, press="press-over")
    assert refusal(store.append_event, boats, over).code == "not_operator"
    mine = store.append_event(boats, MapEvent("result", claim, SESSION, press="press-mine"))
    for n, (actor, code) in enumerate(((OTHER, "not_operator"), (SESSION, None))):
        said = MapEvent(
            "result", {**claim, "actor": actor}, actor, subject=mine.item["id"], if_rev=mine.rev, press=f"press-more-{n}"
        )
        if code is None:
            assert not store.append_event(boats, said).replayed
        else:
            assert refusal(store.append_event, boats, said).code == code
    changes = read("result", lambda now: now, subject="result-00000000beef")
    assert refusal(store.append_event, boats, changes).code == "unknown_ref"


def test_a_time_off_a_clock_that_is_ahead_is_capped(store, boats):
    kept = store.append_event(boats, read("source", source(boats, effective_at=T0 + 9000)))
    assert kept.item["effective_at"] == T0


@pytest.mark.parametrize(
    ("event", "at"),
    [
        (lambda p: read("source", source(p, id="src-" + "0" * 16)), "source.id"),
        (lambda p: read("source", {**source(p), "id": None}), "source.id"),
        (lambda p: read("source", source(p, project="prj-" + "0" * 12)), "source.project"),
        (lambda p: read("result", result(id="idea-000000000001")), "record.id"),
        (lambda p: read("result", idea()), "record.kind"),
        (lambda p: read("result", result("Proven by nothing")), "record.evidence"),
        (lambda p: read("idea", idea(state="settled")), "record.reason"),
        (lambda p: read("result", result(id="result-000000000001"), subject="result-000000000002"), "result.id"),
        (lambda p: read("edge", {"relation": "follows"}), "edge"),
        (lambda p: read("edge", edge("follows", "idea-000000000001", "idea-000000000002", id="edge-" + "0" * 12)), "edge.id"),
    ],
)
def test_what_the_wire_refuses_is_not_stored(world, store, boats, event, at):
    with pytest.raises(wire.MapInvalid) as refused:
        store.append_event(boats, event(boats))
    assert refused.value.at == at
    assert world.events() == []


def test_a_batch_is_stored_whole_or_not_at_all(world, store, boats):
    batch = [read("source", source(boats)), read("result", result("Cites nothing here", "idea-000000000009"))]
    assert refusal(store.append_events, boats, batch).code == "unknown_ref"
    assert (world.events(), world.index()["map_index"]) == ([], [])
    assert refusal(store.append_events, boats, [pin()] * (store_module.MAP_BATCH_MAX + 1)).code == "full"
    assert store.append_events(boats, []) == []


def test_nothing_goes_round_that_may_not(store, boats):
    ids = [store.append_event(boats, pin(idea(f"Idea {n}"), press=f"press-000{n}")).item["id"] for n in range(3)]
    newer = [edge("replaces", start, end) for start, end in zip(ids, ids[1:], strict=False)]
    store.append_events(boats, [read("edge", each) for each in newer])
    back = edge("replaces", ids[2], ids[0])
    with pytest.raises(wire.MapInvalid, match="goes round"):
        store.append_event(boats, read("edge", back))
    store.append_event(boats, read("edge", {**back, "standing": "suggested", "basis": "ambiguous"}))
    store.append_event(boats, read("edge", {**back, "relation": "follows"}))  # work comes back to a question
    everything_in(store.read_as_of(boats))


def test_what_closes_a_branch_can_close_one_and_stays_so(world, store, boats):
    a_line_of_work(world, store, boats)
    first = store.read_as_of(boats).items(["result-000000000001"])["result-000000000001"]
    with pytest.raises(wire.MapInvalid, match="closes a branch"):
        store.append_event(boats, read("result", {**first, "scope": None}))
    claim = result("Somebody says so", proof={"kind": "claim", "pr": None}, id="result-000000000002")
    store.append_event(boats, read("result", claim))
    with pytest.raises(wire.MapInvalid) as refused:
        store.append_event(boats, read("edge", edge("settles", claim["id"], "decision-000000000001")))
    assert refused.value.at == "edge.from_id"


# ── What is quoted ────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_quote_goes_and_everything_else_stays(world, store, boats):
    made = a_line_of_work(world, store, boats)
    other = source(boats, {"kind": "file", "path": "src/fold.py"})
    second = result("It floats", other["id"], id="result-000000000003", outcome="It floats for an hour.")
    store.append_events(boats, [read("source", other), read("result", second)])
    before = everything_in(store.read_as_of(boats))
    with closing(sqlite3.connect(world.path)) as conn:
        assert "folds in two" not in "".join(row[0] for row in conn.execute("SELECT body FROM map_events"))
    events, report = world.events(), source(boats)["id"]
    assert store.purge_quotes(boats, report) == 1
    assert (world.events(), store.purge_quotes(boats, report)) == (events, 0)
    after = everything_in(store.read_as_of(boats))
    by_id = {record["id"]: record for record in after["records"]}
    assert by_id["result-000000000001"]["outcome"] is None
    assert by_id["result-000000000003"]["outcome"] == "It floats for an hour."
    assert by_id[made]["title"] == "Would wax help?"
    assert {**after, "records": [{**each, "outcome": 0} for each in after["records"]]} == {
        **before,
        "records": [{**each, "outcome": 0} for each in before["records"]],
    }
    store.rebuild_index(boats)
    assert everything_in(store.read_as_of(boats)) == after
    # Reading the source again says nothing new, so it does not bring the quote back.
    said = result("Two folds hold", report, id="result-000000000001", scope=SCOPE, reason="Measured twice")
    assert store.append_event(boats, read("result", said)).item["outcome"] is None
    assert store.purge_quotes(boats) == 3  # both versions of the question, and the other result
    assert refusal(store.purge_quotes, "prj-" + "0" * 12).code == "unknown_project"


# ── Room ──────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_an_agent_never_takes_the_room_of_the_operator(store, boats, monkeypatch):
    monkeypatch.setattr(store_module, "MAP_EVENTS_MAX", 4)
    monkeypatch.setattr(store_module, "MAP_OPERATOR_EVENTS", 2)
    paths = [source(boats, {"kind": "file", "path": f"src/{n}.py"}) for n in range(3)]
    assert refusal(store.append_events, boats, [read("source", each) for each in paths]).code == "full"
    store.append_events(boats, [read("source", each) for each in paths[:2]])
    store.append_events(boats, [pin(press="press-0001"), pin(press="press-0002")])
    assert refusal(store.append_event, boats, pin(press="press-0003")).code == "full"
    assert store.append_event(boats, pin(press="press-0002")).replayed  # a retry needs no room


@pytest.mark.parametrize("bound", ["MAP_PROJECT_MAX_BYTES", "MAP_STORE_MAX_BYTES"])
def test_the_bytes_are_bounded_and_quotes_count(world, store, boats, monkeypatch, bound):
    store.append_event(boats, read("source", source(boats)))
    with closing(sqlite3.connect(world.path)) as conn:
        held = conn.execute("SELECT SUM(bytes) FROM map_events").fetchone()[0]
    monkeypatch.setattr(store_module, "MAP_OPERATOR_BYTES", 0)
    monkeypatch.setattr(store_module, bound, held + 1500)
    long = result("Long", source(boats)["id"], outcome="x" * 1500)
    assert refusal(store.append_event, boats, read("result", long)).code == "full"
    store.append_event(boats, read("result", {**long, "outcome": None}))


def test_a_session_adds_only_so_much(store, boats, monkeypatch):
    monkeypatch.setattr(store_module, "MAP_SESSION_EVENTS_MAX", 2)

    def proposes(actor, *presses):
        said = idea(actor=actor, state="proposed")
        return store.append_events(boats, [MapEvent("idea", said, actor, press=press) for press in presses])

    assert refusal(proposes, SESSION, "press-0001", "press-0002", "press-0003").code == "full"
    proposes(SESSION, "press-0001", "press-0002")
    assert refusal(proposes, SESSION, "press-0003").code == "full"
    proposes(OTHER, "press-0001")


def test_a_disk_with_no_room_is_a_refusal_that_stores_nothing(world, store, boats):
    kept = store.append_event(boats, pin())
    events, index = world.events(), world.index()
    ((_, conn),) = store.db._kept
    pages = conn.execute("PRAGMA page_count").fetchone()[0]
    conn.execute(f"PRAGMA max_page_count = {pages}")
    wordy = [pin(idea(f"Idea {n}", detail="w" * 2000), press=f"press-{n:04}x") for n in range(200)]
    assert refusal(store.append_events, boats, wordy).code == "full"
    assert (world.events(), world.index()) == (events, index)
    assert store.append_event(boats, pin()).item == kept.item
    fresh = world.store()  # there is room again
    assert len(fresh.append_events(boats, wordy)) == 200


def test_only_a_disk_with_no_room_is_called_full(world, store, boats):
    with RackDb(world.path).write() as conn:
        conn.execute("DROP TABLE map_index_cites")
    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        store.append_event(boats, read("source", source(boats)))


# ── Projects ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_no_id_of_a_project_resolves_in_another(world, store, boats):
    kites = store.enroll_project(str(world.serve(make_repository(world.root / "kites"))), "Kite shop").id
    made = a_line_of_work(world, store, boats)
    ids = [made, "result-000000000001", "decision-000000000001", source(boats)["id"]]
    assert set(store.read_as_of(boats).items(ids)) == set(ids)
    view = store.read_as_of(kites)
    assert (view.rev, view.items(ids), view.edges(ids), view.citing(ids[3])) == (0, {}, ([], False), ([], None))
    assert all(view.history(ref) == ([], None) for ref in ids)
    for ref in ids:  # refused as one that never was
        said = pin(idea(evidence=[ref]))
        never = pin(idea(evidence=[ref[:-4] + "ffff"]))
        assert str(refusal(store.append_event, kites, said)) == str(refusal(store.append_event, kites, never))
        assert refusal(store.append_event, kites, said).code == "unknown_ref"
    other = pin(lambda now: now, subject=made, if_rev=1)
    assert refusal(store.append_event, kites, other).code == "unknown_ref"
    with pytest.raises(wire.MapInvalid):
        store.append_event(kites, read("source", source(boats)))
    # The same path in both is two sources, and the same press in both is two presses.
    assert source(kites)["id"] != source(boats)["id"]
    a_line_of_work(world, store, kites)
    assert store.rebuild_index(kites) == 11
    assert len(everything_in(store.read_as_of(boats))["records"]) == 3


def test_a_project_is_one_repository_with_all_its_worktrees(world, store, boats):
    git("worktree", "add", "-q", "-b", "wax", str(world.root / "trees" / "wax"), cwd=world.root / "boats")
    (world.root / "trees" / "wax" / "src").mkdir()
    for path in ("boats", "trees/wax", "trees/wax/src"):
        again = store.enroll_project(str(world.root / path), "Another label")
        assert (again.id, again.label, again.rev) == (boats, "Paper boats", 1)
    assert store.projects() == [again]
    assert again.wire() == {"id": boats, "label": "Paper boats"}
    assert again.repository.root == os.path.realpath(world.root / "boats")


def test_a_submodule_is_no_part_of_the_repository_around_it(world, store, boats):
    make_repository(world.root / "sails")
    git("submodule", "add", "-q", str(world.root / "sails"), "sails", cwd=world.root / "boats")
    inner = world.root / "boats" / "sails"
    assert misplaced(store.enroll_project, str(inner), "Sails") == "not_served"
    world.serve(inner)
    sails = store.enroll_project(str(inner), "Sails").id
    assert sails != boats and store.standing(boats) is None
    shutil.rmtree(inner)
    assert misplaced(store.enroll_project, str(inner), "Sails") == "no_repository"
    assert store.standing(sails) == "moved"


def test_clones_with_one_name_are_two_projects(world, store, boats):
    (world.root / "copies").mkdir()
    git("clone", "-q", str(world.root / "boats"), str(world.root / "copies" / "boats"), cwd=world.root)
    copy = world.serve(world.root / "copies" / "boats")
    assert store.enroll_project(str(copy), "Paper boats").id != boats
    assert [project.label for project in store.projects()] == ["Paper boats"] * 2


def test_a_place_that_nobody_can_tell_is_refused(world, store, boats):
    assert misplaced(repository_at, str(world.root), world.rows) == "no_repository"
    assert misplaced(repository_at, str(world.root / "nowhere"), world.rows) == "no_repository"
    world.rows.append({"key": "twice", "path": str(world.root / "boats")})
    assert misplaced(store.enroll_project, str(world.root / "boats"), "x") == "ambiguous"
    assert misplaced(store.read_as_of, boats) == "ambiguous"
    kites = make_repository(world.root / "kites")
    world.rows[1] = {"key": world.rows[0]["key"], "path": str(kites)}
    assert misplaced(store.append_event, boats, pin()) == "ambiguous"
    world.rows = []
    assert store.standing(boats) == "not_served"
    world.rows = None
    assert store.standing(boats) == "unavailable"
    with pytest.raises(ValueError, match="unknown reason"):
        ScopeRefused("nope", "x")
    with pytest.raises(ValueError, match="unknown refusal"):
        MapRefused("nope", "x")


def test_a_git_directory_that_cannot_be_read_or_that_lost_its_mark(world, store, boats):
    broken = world.serve(world.root / "broken")
    broken.mkdir()
    (broken / ".git").write_text(f"gitdir: {world.root / 'nowhere'}\n")
    assert misplaced(store.enroll_project, str(broken), "Broken") == "no_repository"
    (world.root / "boats" / ".git" / "description").unlink()
    assert store.standing(boats) == "moved"
    store.reconcile_project(boats, str(world.root / "boats"), if_rev=1)
    assert store.standing(boats) is None


def test_a_repository_that_moved_waits_for_the_operator(world, store, boats):
    key = world.rows[0]["key"]
    store.append_event(boats, pin())
    world.now += 100
    (world.root / "boats").rename(world.root / "ships")
    world.rows = [{"key": "ships-1", "path": str(world.root / "ships")}]
    for call in (lambda: store.read_as_of(boats), lambda: store.append_event(boats, pin(press="press-0002"))):
        assert misplaced(call) == "moved"
    world.now += 100
    moved = store.reconcile_project(boats, str(world.root / "ships"), if_rev=1)
    assert (moved.id, moved.rev, moved.repository.key, store.standing(boats)) == (boats, 2, "ships-1", None)
    assert len(store.read_as_of(boats).records()[0]) == 1
    assert store.reconcile_project(boats, str(world.root / "ships"), if_rev=2) == moved
    assert refusal(store.reconcile_project, boats, str(world.root / "ships"), if_rev=1).current == moved
    # What the old key says of the time after the repository was last seen there is anybody's.
    assert [store.project_of_record(key, T0 + at) for at in (-900, 0, 1, 200)] == [boats, boats, None, None]
    assert store.project_of_record("ships-1", T0 + 1) == boats
    kites = store.enroll_project(str(world.serve(make_repository(world.root / "kites"))), "Kite shop").id
    assert misplaced(store.reconcile_project, kites, str(world.root / "ships"), if_rev=1) == "taken"


def test_another_repository_in_the_same_place_is_not_the_project(world, store, boats):
    key = world.rows[0]["key"]
    made = store.append_event(boats, pin()).item["id"]
    world.now += 100
    shutil.rmtree(world.root / "boats")
    make_repository(world.root / "boats")
    here = str(world.root / "boats")
    assert (store.standing(boats), misplaced(store.enroll_project, here, "New")) == ("moved", "moved")
    new = store.enroll_project(here, "New", anew=True)
    assert new.id != boats and store.standing(new.id) is None
    assert store.read_as_of(new.id).items([made]) == {}
    assert (store.standing(boats), misplaced(store.read_as_of, boats)) == ("moved", "moved")
    assert [store.project_of_record(key, T0 + at) for at in (0, 50, 100)] == [boats, None, new.id]
    assert store.project_of_record(None, T0) is None and store.project_of_record("nobody", T0) is None


def test_the_settings_have_a_revision_and_off_is_off(world, store, boats):
    store.append_event(boats, pin())
    renamed = store.change_project(boats, if_rev=1, label="Boats of paper")
    assert (renamed.label, renamed.enabled, renamed.rev) == ("Boats of paper", True, 2)
    stale = refusal(store.change_project, boats, if_rev=1, enabled=False)
    assert (stale.code, stale.current) == ("stale_rev", renamed)
    with pytest.raises(wire.MapInvalid):
        store.change_project(boats, if_rev=2, label="two\nlines")
    store.change_project(boats, if_rev=2, enabled=False)
    for call in (lambda: store.read_as_of(boats), lambda: store.append_event(boats, pin())):
        assert refusal(call).code == "off"
    store.change_project(boats, if_rev=3, enabled=True)
    assert store.read_as_of(boats).rev == 1  # the settings are no event of the map
    assert refusal(store.read_as_of, "prj-" + "0" * 12).code == "unknown_project"


def test_there_is_a_most_of_projects_and_an_id_is_used_once(world, boats, monkeypatch):
    ids = iter([boats, "prj-00000000000a", "idea-00000000000a", "idea-00000000000a", "idea-00000000000b"])
    store = world.store(new_id=lambda _prefix: next(ids))
    kites = world.serve(make_repository(world.root / "kites"))
    assert store.enroll_project(str(kites), "Kite shop").id == "prj-00000000000a"
    kept = store.append_events(boats, [pin(press="press-0001"), pin(press="press-0002")])
    assert [each.item["id"] for each in kept] == ["idea-00000000000a", "idea-00000000000b"]
    monkeypatch.setattr(store_module, "MAP_PROJECTS_MAX", 2)
    third = world.serve(make_repository(world.root / "tops"))
    assert refusal(store.enroll_project, str(third), "Tops").code == "full"


# ── The file ──────────────────────────────────────────────────────────────────────────────────────────────────────


def whole(path):
    """The version, what each table, index and trigger was made with, and every row. Opened as a file: nothing migrates it."""
    with closing(sqlite3.connect(path)) as conn:
        made = dict(conn.execute("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL"))
        tables = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        return (
            conn.execute("PRAGMA user_version").fetchone()[0],
            made,
            {t: list(conn.execute(f'SELECT * FROM "{t}"')) for t in tables},
        )


def test_a_populated_file_from_before_gains_the_tables_and_loses_nothing(world, monkeypatch):
    (before,) = [n for n, rung in enumerate(rack_db.MIGRATIONS) if "CREATE TABLE map_projects " in rung]
    # Of the rungs since, the map's own: one of another part, which may come between two of these, adds to tables that are not the map's.
    since = tuple(rung for rung in rack_db.MIGRATIONS[before:] if " map_" in rung)
    monkeypatch.setattr(rack_db, "MIGRATIONS", rack_db.MIGRATIONS[:before] + since)
    monkeypatch.setattr(rack_db, "SCHEMA_VERSION", before + len(since))
    with closing(sqlite3.connect(world.path, isolation_level=None)) as conn:
        for step, script in enumerate(rack_db.MIGRATIONS[:before]):
            conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {step + 1};\nCOMMIT;")
        conn.executescript(
            "INSERT INTO lead_runs (id, title, lead_identity, parallel_max, spawn_cap, state, created_at)"
            " VALUES ('R0101-ab12', 'before', 'x', 2, 4, 'open', 0);"
            "INSERT INTO decisions (key, source, title, detail, opened_at, blocking, state, answer, fingerprint)"
            " VALUES ('D-1', 'lead', 'which?', 'd', 0, 1, 'answered', 'this one', 'f');"
            "INSERT INTO findings (seq, id, state, rev, repeats, source_lineage, created_at, updated_at, made)"
            " VALUES (1, 'FND-00000001', 'deferred', 1, 0, 'l', 0, 0, '{}');"
            "INSERT INTO settings_requests VALUES ('SR-1', 'l', 's', 'why', '[]', 0, 1, 'open', NULL);"
        )
    version, made, rows = whole(world.path)
    assert version == before
    for _ in range(2):  # the second time as a new bridge
        with RackDb(world.path).read() as conn:
            assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        now, made_now, rows_now = whole(world.path)
        assert now == rack_db.SCHEMA_VERSION
        assert {name: made_now[name] for name in made} == made
        assert {name: rows_now[name] for name in rows} == rows
        assert all(name.startswith("map_") for name in set(rows_now) - set(rows))
    store = world.store()
    project = store.enroll_project(str(world.root / "boats"), "Paper boats").id
    a_line_of_work(world, store, project)
    before_reopen, after = views(store, project), whole(world.path)
    assert views(world.store(), project) == before_reopen
    assert whole(world.path) == after
    assert {name: after[2][name] for name in rows} == rows


@pytest.mark.parametrize(
    "change",
    [
        "DELETE FROM map_projects",
        "UPDATE map_projects SET id = 'x'",
        "DELETE FROM map_bindings",
        "UPDATE map_bindings SET repo_key = 'x', left_at = at",
        "UPDATE map_bindings SET left_at = NULL",
        "DELETE FROM map_events",
        "UPDATE map_events SET observed_at = 0",
        "UPDATE map_events SET body = '{}'",
        "UPDATE map_quotes SET quotes = '{}'",
    ],
)
def test_the_file_itself_keeps_what_was_said(world, store, boats, change):
    """Nothing edits it but an erase, which says so in the file first (`MapStore.erase_text`, test_map_erase.py)."""
    a_line_of_work(world, store, boats)
    before = whole(world.path)
    with pytest.raises(sqlite3.IntegrityError, match="never"), RackDb(world.path).write() as conn:
        conn.execute(change)
    assert whole(world.path) == before


def test_a_transaction_that_never_began_says_why(world, store, monkeypatch):
    monkeypatch.setattr(rack_db, "BUSY_TIMEOUT", 0.05)
    with closing(sqlite3.connect(world.path, isolation_level=None)) as other:
        with RackDb(world.path).read():
            pass
        other.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError, match="locked"), RackDb(world.path).write():
            pass
        other.execute("ROLLBACK")


def test_no_message_quotes_what_was_sent(store, boats):
    marker = "sentinel-" + "x" * 300
    with pytest.raises(wire.MapInvalid) as refused:
        store.append_event(boats, pin(idea(marker)))
    assert "sentinel" not in str(refused.value)
    assert "sentinel" not in json.dumps(str(refusal(store.append_event, boats, pin(idea(evidence=["idea-00000000beef"])))))


def test_no_statement_walks_a_whole_project(world, store, boats, monkeypatch):
    """SQLite takes a project for a few rows and, left to choose, reads all of them. So each statement's plan is asked: every table
    of the map is searched by more than the project, but for the sums and the newest event, which an index answers alone."""
    asked = []
    execute = rack_db._Kept.execute

    def note(conn, sql, *args):
        if " map_" in sql and "INTO map_" not in sql:
            asked.append((sql, [row["detail"] for row in execute(conn, f"EXPLAIN QUERY PLAN {sql}", *args)]))
        return execute(conn, sql, *args)

    store.append_event(boats, pin(press="press-0001x"))  # the first write makes the index
    monkeypatch.setattr(rack_db._Kept, "execute", note)
    made = a_line_of_work(world, store, boats)
    view = store.read_as_of(boats, known_at=T0 + 100)
    view.items([made]), view.edges([made]), view.history(made), view.citing(made)
    store.purge_quotes(boats, source(boats)["id"])
    store.append_event(boats, read("edge", edge("replaces", made, store.append_event(boats, pin(press="press-0002")).item["id"])))
    assert len({sql for sql, _ in asked}) > 15
    walks = {
        (sql, step)
        for sql, steps in asked
        for step in steps
        if "map_projects" not in step
        and "map_index_state" not in step
        and "map_eras" not in step  # a project has MAP_ERASURES_MAX of them at the most
        and "SUM(bytes)" not in sql
        and "ORDER BY rev DESC LIMIT 1" not in sql
        and "MAX(rev)" not in sql
        if "map_" in step and step.startswith(("SCAN", "SEARCH")) and step.endswith("(project=?)")
    }
    assert walks == set()
