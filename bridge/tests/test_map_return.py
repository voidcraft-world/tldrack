"""Where the operator left a project (`project_map/return_point.py`, `return_routes.py`): the exchange that the browser reads too, and
the ops over real HTTP on a rack with two projects, whose runs a real LEAD store keeps.

`World` is `test_map_routes.py`'s. A bridge that starts again is a second store on the same file."""

import copy
import dataclasses
import json
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

import pytest
from test_map_routes import BOATS, KITES, OPERATOR, PAGE, World, search
from test_map_run_sources import ANSWERED_FROM, MERGED
from test_map_store import idea, pin
from test_memory_routes import PANE_OF

from tldrack.features import PROJECT_MAP
from tldrack.project_map import return_routes, routes, store, wire
from tldrack.project_map.access import Caller
from tldrack.project_map.return_point import ReturnPoint, ReturnPoints
from tldrack.project_map.store import MapStore
from tldrack.rack_db import RackDb

FIXTURE = json.loads((Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/map-return.json").read_text(encoding="utf-8"))
EXCHANGE = {step["note"]: step for step in FIXTURE["exchange"]}


# ── The wire ──────────────────────────────────────────────────────────────────────────────────────────────────────


def check_reply(op, status, reply):
    if status != 200:
        return return_routes.check_return_error(reply)
    return return_routes.OPS[op].check(reply)


def checked(case):
    step = EXCHANGE[case["step"]]
    root = {"it": copy.deepcopy(step[case["of"]])}
    *path, last = ["it", *case["at"]]
    parent = root
    for key in path:
        parent = parent[key]
    if case.get("absent"):
        del parent[last]
    else:
        parent[last] = case["value"]
    if case["of"] == "request":
        return return_routes.check_return_request(root["it"])
    return check_reply(step["request"]["op"], step["status"], root["it"])


@pytest.mark.parametrize("step", FIXTURE["exchange"], ids=lambda step: step["note"])
def test_reads_the_exchange(step):
    assert return_routes.check_return_request(copy.deepcopy(step["request"])) == step["request"]
    assert check_reply(step["request"]["op"], step["status"], copy.deepcopy(step["reply"])) == step["reply"]
    assert step["status"] == (200 if "code" not in step["reply"] else wire.MAP_REFUSALS[step["reply"]["code"]])


@pytest.mark.parametrize("case", FIXTURE["accepted"], ids=lambda case: case["why"])
def test_accepts(case):
    assert checked(case)


@pytest.mark.parametrize("case", FIXTURE["refused"], ids=lambda case: case["why"])
def test_refuses_at_the_same_place(case):
    with pytest.raises(wire.MapInvalid) as refused:
        checked(case)
    assert refused.value.at == case["refused_at"]


# ── A rack ────────────────────────────────────────────────────────────────────────────────────────────────────────


class Rack(World):
    """The world of the map's routes, as the operator's page asks it for its points."""

    def back(self, request, *, status=200, **more):
        sent = {"headers": OPERATOR, **more}
        response, text = self.rack.call("POST", "/map", request, **sent)
        assert response.status == status, text
        reply = json.loads(text)
        check_reply(request["op"], status, copy.deepcopy(reply))
        return reply

    def denied(self, code, request, **more):
        reply = self.back(request, status=wire.MAP_REFUSALS[code], **more)
        assert reply["code"] == code, reply
        return reply

    def left(self, project):
        return self.back({"op": "return_point", "project": project})

    def opens(self, project, ref, if_rev, *, known_at=None, code=None):
        """The operator selects something and opens it: the two requests that a page sends."""
        rev = self.select(project, ref, known_at=known_at)["rev"]
        asked = {"op": "remember_focus", "project": project, "if_rev": if_rev, "ref": ref, "rev": rev, "known_at": known_at}
        return self.denied(code, asked) if code else self.back(asked)

    def reviews(self, project, through, if_rev, *, code=None):
        asked = {"op": "acknowledge_through", "project": project, "if_rev": if_rev, "through": through}
        return self.denied(code, asked) if code else self.back(asked)

    def change(self, op, project, if_rev, point="focus", *, code=None):
        asked = {"op": f"{op}_return", "project": project, "point": point, "if_rev": if_rev}
        return self.denied(code, asked) if code else self.back(asked)

    def question(self, project, title):
        """The id of the question with this title, once its run was opened."""
        records = self.select(project, self.run_ref(project))["records"]
        return next(record["id"] for record in records if record["title"] == title)

    def kept(self):
        with closing(sqlite3.connect(self.map.store.db.path)) as conn:
            return conn.execute("SELECT * FROM map_return_points ORDER BY project, point").fetchall()

    def again(self):
        """What the operator's page is told by a bridge that starts now, on the same file."""
        store = MapStore(RackDb(self.map.store.db.path), self.map.store.served, clock=self.clock)
        answers = routes.MapRoutes(dataclasses.replace(self.map, store=store), log=lambda _line: None)
        return lambda project: answers.answer({"op": "return_point", "project": project}, lambda: Caller(not_operator=None))[1]

    def give_run_to(self, repo):
        with self.runs.db.write() as conn:
            conn.execute("UPDATE lead_runs SET repo = ? WHERE id = ?", (repo, self.run_id))


@pytest.fixture
def world(tmp_path, monkeypatch):
    built = Rack(tmp_path, monkeypatch)
    built.fill()
    yield built
    built.httpd.shutdown()
    built.httpd.server_close()


@pytest.fixture
def boats(world):
    return world.enroll()["id"]


NOTHING = {"rev": 0, "can_undo": False, "lost": False, "point": None}
NOT_REVIEWED = {"rev": 0, "can_undo": False, "point": None}


def test_a_first_visit_has_nothing_to_go_back_to_and_looking_at_that_keeps_nothing(world, boats):
    first = world.left(boats)
    assert (first["focus"], first["reviewed"], first["rev"]) == (NOTHING, NOT_REVIEWED, 0)
    world.change("undo", boats, 0, code="bad_transition")
    for op in ("clear", "forget"):
        assert world.change(op, boats, 0) == {"ok": True, "point": "focus", "rev": 0, "can_undo": False, "replayed": True}
    assert world.kept() == []


def test_the_last_question_is_there_after_other_projects_many_results_and_a_restart(world, boats):
    """The done-when: dozens of later results do not take its place, and what was said of it since is beside what was seen."""
    kites = world.enroll(KITES, "Kites")["id"]
    branch = world.question(boats, "How far?")
    seen = next(each for each in world.select(boats, branch)["records"] if each["id"] == branch)
    world.opens(boats, branch, 0)
    looked = world.left(boats)["rev"]
    world.reviews(boats, looked, 0)

    first_run = world.run_id
    world.run_id = world.start("Fly the kites", repo=KITES)
    world.ask("Which wind?")
    other = world.question(kites, "Which wind?")
    world.opens(kites, other, 0)
    for number in range(2, 4):
        world.run_id = world.start(f"Fold more boats {number}", repo=BOATS)
        for step in range(1, 13):
            world.step(f"S{step}", "How far?")  # the title of the question, on other work
            world.close(f"S{step}", MERGED)
        world.runs.end(world.run_id, "Done.")
        world.select(boats, world.run_ref(boats))
    world.run_id = first_run
    with world.runs.db.read() as conn:
        (key,) = conn.execute("SELECT key FROM decisions WHERE title = 'How far?'").fetchone()
    world.inbox.answer(key, "text", "Twice.", via=ANSWERED_FROM)

    back = world.again()(boats)
    focus = back["focus"]["point"]
    assert (focus["ref"], focus["seen"], focus["changed"]) == (branch, seen, "changed")
    assert (focus["seen"]["state"], focus["now"]["state"], focus["now"]["answer"]) == ("asked", "answered", "Twice.")
    assert back["reviewed"]["point"]["through"] == looked < back["rev"] - 24
    assert back["focus"]["rev"] == back["reviewed"]["rev"] == 1, "nothing but the operator moved them"
    assert world.again()(kites)["focus"]["point"]["ref"] == other


def test_nothing_but_a_move_moves_a_point(world, boats):
    branch = world.question(boats, "How far?")
    world.opens(boats, branch, 0)
    world.reviews(boats, world.left(boats)["rev"], 0)
    kept = world.kept()
    world.ask("One more?")
    world.report("S9", title="Late work")
    for asked in ({"op": "projects"}, {"op": "runs", "project": boats}, search(boats, "way")):
        world.ask_map(asked)
    for ref in (None, world.run_ref(boats), world.question(boats, "Which way?")):
        world.select(boats, ref)
    world.ask_map({"op": "source", "project": boats, "source": world.run_ref(boats)})
    world.map.store.rebuild_index(boats)
    world.runs.end(world.run_id, "Done.")
    for path in ("/snapshot", "/map"):
        assert world.rack.call("GET", path, headers=PAGE)[0].status == 200
    world.left(boats)
    assert world.kept() == kept


def test_one_point_does_not_move_the_other_and_neither_is_an_event_of_the_project(world, boats):
    branch = world.question(boats, "How far?")
    events, rev = world.events(), world.left(boats)["rev"]
    world.opens(boats, branch, 0)
    assert world.left(boats)["reviewed"] == NOT_REVIEWED
    world.reviews(boats, rev, 0)
    world.change("forget", boats, 1)
    after = world.left(boats)
    assert after["reviewed"]["point"]["through"] == rev and after["focus"]["point"] is None
    assert (world.events(), after["rev"]) == (events, rev)


# ── What moved on ─────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_report_that_was_saved_again_shows_both_and_keeps_what_was_seen(world, boats):
    ref = wire.source_id(boats, {"kind": "report", "run": world.run_id, "step": "S1"})
    world.opens(boats, ref, 0)
    kept = world.kept()
    first = world.left(boats)["focus"]["point"]
    assert first["changed"] == "same" and first["now"]["latest"] == first["seen"]["revision"]
    (world.folder / "S1.md").write_text("Something else.", encoding="utf-8")
    moved = world.left(boats)["focus"]["point"]  # nobody opened the run in between
    assert moved["seen"] == first["seen"] and moved["changed"] == "changed"
    assert moved["now"]["latest"] not in (None, first["seen"]["revision"])
    assert world.kept() == kept


def test_a_step_whose_head_moved_and_was_merged_shows_the_claim_that_was_seen(world, boats):
    world.step("S5", "Fold the sail")
    world.close("S5")
    records = world.select(boats, world.run_ref(boats))["records"]
    ref = next(record["id"] for record in records if record["title"] == "Fold the sail")
    world.opens(boats, ref, 0)
    world.close("S5", MERGED)
    focus = world.left(boats)["focus"]["point"]
    assert (focus["seen"]["proof"]["kind"], focus["now"]["proof"]["kind"]) == ("claim", "merge")
    assert focus["changed"] == "changed" and focus["now"]["rev"] > focus["rev"] == focus["seen"]["rev"]


def test_a_source_that_nothing_pins_is_not_called_the_same(world, boats):
    world.opens(boats, world.run_ref(boats), 0)
    assert world.left(boats)["focus"]["point"]["changed"] == "unknown"


def test_the_time_that_it_was_seen_from_comes_back_and_has_to_fit_the_view(world, boats):
    branch = world.question(boats, "How far?")
    then = int(world.clock.now)
    world.clock.now += 600
    world.ask("One more?")
    rev = world.select(boats, world.run_ref(boats))["rev"]
    asked = {"op": "remember_focus", "project": boats, "if_rev": 0, "ref": branch, "rev": rev, "known_at": then}
    assert "rev" in world.denied("invalid", asked)["error"]
    world.denied("ahead", {**asked, "known_at": then + 90_000})
    world.denied("ahead", {**asked, "known_at": None, "rev": rev + 1})
    world.opens(boats, branch, 0, known_at=then)
    focus = world.left(boats)["focus"]["point"]
    assert (focus["ref"], focus["known_at"], focus["changed"]) == (branch, then, "same")


def test_an_idea_is_a_question_too_and_stays_when_the_run_it_came_from_does_not(world, boats):
    asked = {"op": "remember_focus", "project": boats, "if_rev": 0, "ref": "idea-" + "0" * 12, "rev": 1, "known_at": None}
    origin = world.run_ref(boats)
    world.select(boats, origin)
    world.denied("unknown_ref", asked)
    kept = world.map.store.append_event(boats, pin(idea("Would wax help?", origin=origin)))
    world.back({**asked, "ref": kept.item["id"], "rev": kept.rev})
    world.give_run_to(KITES)
    focus = world.left(boats)["focus"]["point"]
    assert (focus["now"]["title"], focus["changed"]) == ("Would wax help?", "same")


# ── Two tabs, and one that was away ───────────────────────────────────────────────────────────────────────────────


def test_of_two_tabs_at_one_revision_one_moves_the_point_and_the_other_is_told(world, boats):
    refs = [world.question(boats, title) for title in ("How far?", "Which way?")]
    rev, start, replies = world.left(boats)["rev"], threading.Barrier(2), {}

    def press(ref):
        asked = {"op": "remember_focus", "project": boats, "if_rev": 0, "ref": ref, "rev": rev, "known_at": None}
        start.wait(5)
        response, text = world.rack.call("POST", "/map", asked, headers=OPERATOR)
        replies[ref] = (response.status, json.loads(text))

    tabs = [threading.Thread(target=press, args=(ref,)) for ref in refs]
    for tab in tabs:
        tab.start()
    for tab in tabs:
        tab.join(10)
    assert sorted(status for status, _ in replies.values()) == [200, 409]
    (won,) = (ref for ref, (status, _) in replies.items() if status == 200)
    (lost,) = (reply for status, reply in replies.values() if status == 409)
    assert lost["current"] == {"kind": "return_point", "point": "focus", "rev": 1, "can_undo": True}
    assert world.left(boats)["focus"]["point"]["ref"] == won


def test_what_was_sent_before_the_operator_went_on_lands_nowhere(world, boats):
    """A tab that was offline sends what it had: an acknowledgement of less, and a focus from before the point was forgotten."""
    world.question(boats, "How far?")
    early = world.left(boats)["rev"]
    world.ask("One more?")
    late = world.select(boats, world.run_ref(boats))["rev"]
    world.reviews(boats, late, 0)
    world.reviews(boats, early, 0, code="stale_rev")
    world.reviews(boats, early, 1, code="bad_transition")  # nor once that tab has read the point again
    world.reviews(boats, late + 1, 1, code="ahead")
    assert world.reviews(boats, late, 0)["replayed"], "the same press, whose answer was lost"
    assert world.left(boats)["reviewed"]["point"]["through"] == late

    branch = world.question(boats, "How far?")
    world.opens(boats, branch, 0)
    world.change("forget", boats, 1)
    world.opens(boats, branch, 0, code="stale_rev")
    world.opens(boats, branch, 1, code="stale_rev")
    assert world.left(boats)["focus"]["point"] is None


def test_the_same_thing_opened_again_keeps_the_one_before_it(world, boats):
    one, two = (world.question(boats, title) for title in ("How far?", "Which way?"))
    world.opens(boats, one, 0)
    world.opens(boats, two, 1)
    world.ask("One more?")  # the project goes on, and the question does not change
    assert world.opens(boats, two, 2)["replayed"]
    world.change("undo", boats, 2)
    assert world.left(boats)["focus"]["point"]["ref"] == one


# ── Undo, clear and forget ────────────────────────────────────────────────────────────────────────────────────────


def test_a_move_is_undone_and_done_again_and_a_clear_too(world, boats):
    one, two = (world.question(boats, title) for title in ("How far?", "Which way?"))

    def focus():
        point = world.left(boats)["focus"]["point"]
        return point["ref"] if point is not None else None

    world.opens(boats, one, 0)
    world.change("undo", boats, 1)
    assert focus() is None, "what was there before the first move is nothing"
    world.change("undo", boats, 2)
    world.opens(boats, two, 3)
    for rev, there in ((4, one), (5, two), (6, one)):
        world.change("undo", boats, rev)
        assert focus() == there
    world.change("clear", boats, 7)
    assert focus() is None
    assert world.change("clear", boats, 8)["replayed"]
    world.change("undo", boats, 8)
    assert focus() == one
    world.change("undo", boats, 8, code="stale_rev")


def test_a_boundary_goes_back_only_by_an_undo(world, boats):
    world.question(boats, "How far?")
    late = world.left(boats)["rev"]
    world.reviews(boats, late - 2, 0)
    world.reviews(boats, late, 1)
    world.reviews(boats, late - 1, 2, code="bad_transition")
    world.change("undo", boats, 2, "reviewed")
    assert world.left(boats)["reviewed"]["point"]["through"] == late - 2


def test_forget_leaves_no_trace_but_the_count_and_waits_for_no_project(world, boats):
    one, two = (world.question(boats, title) for title in ("How far?", "Which way?"))
    world.opens(boats, one, 0)
    world.opens(boats, two, 1)
    world.reviews(boats, 3, 0)
    world.operate({"op": "configure", "project": boats, "if_rev": 1, "label": None, "enabled": False})
    world.denied("off", {"op": "return_point", "project": boats})
    world.change("clear", boats, 2, code="off")
    world.change("forget", boats, 1, code="stale_rev")
    assert world.change("forget", boats, 2)["can_undo"] is False
    world.rows = []  # and nothing serves its repository any more
    world.change("forget", boats, 1, "reviewed")
    assert world.kept() == [(boats, "focus", 3, None, None, 0, 0), (boats, "reviewed", 2, None, None, 0, 0)]
    assert world.change("forget", boats, 3)["replayed"]
    world.change("forget", "prj-" + "0" * 12, 0, code="unknown_project")
    world.rack.switches.save({"set": {PROJECT_MAP: False}})
    world.change("forget", boats, 3, code="off")


# ── What is no longer the project's ───────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("ref_of", ["question", "report", "result"])
def test_what_is_no_longer_the_projects_is_discarded_and_not_shown(world, boats, ref_of):
    refs = {
        "question": world.question(boats, "How far?"),
        "report": wire.source_id(boats, {"kind": "report", "run": world.run_id, "step": "S1"}),
        "result": world.question(boats, "Look into it"),
    }
    world.opens(boats, refs[ref_of], 0)
    world.give_run_to(KITES)
    focus = world.left(boats)["focus"]
    assert focus == {"rev": 1, "can_undo": True, "lost": True, "point": None}
    assert refs[ref_of] not in str(world.kept()), "nor is it kept"
    world.give_run_to(BOATS)
    assert world.left(boats)["focus"] == focus, "what was discarded does not come back"
    world.change("clear", boats, 1)
    assert world.left(boats)["focus"]["lost"] is False


def test_what_was_there_before_is_looked_at_too_and_an_undo_never_brings_a_revoked_one_back(world, boats):
    gone = world.question(boats, "How far?")
    first_run = world.run_id
    world.opens(boats, gone, 0)
    world.run_id = world.start("Second", repo=BOATS)
    world.ask("Which paper?")
    here = world.question(boats, "Which paper?")
    world.opens(boats, here, 1)
    world.run_id = first_run
    world.give_run_to(None)
    focus = world.left(boats)["focus"]
    assert (focus["point"]["ref"], focus["can_undo"], focus["rev"]) == (here, False, 2)
    assert gone not in str(world.kept())
    world.change("undo", boats, 2, code="bad_transition")
    view = world.select(boats, None)
    asked = {"op": "remember_focus", "project": boats, "if_rev": 2, "ref": gone, "rev": view["rev"], "known_at": None}
    world.denied("unknown_ref", asked)


def test_an_undo_to_a_revoked_one_before_anybody_looked_says_that_it_is_lost(world, boats):
    one, two = (world.question(boats, title) for title in ("How far?", "Which way?"))
    world.opens(boats, one, 0)
    world.opens(boats, two, 1)
    world.give_run_to(KITES)
    undone = world.change("undo", boats, 2)
    assert one not in json.dumps(undone), "a move does not say what it moved to"
    assert world.left(boats)["focus"] == {"rev": 3, "can_undo": False, "lost": True, "point": None}


def test_a_discard_leaves_a_point_that_was_moved_meanwhile(world, boats):
    points = ReturnPoints(world.map.store)
    old, new = ({"ref": ref, "rev": 1, "known_at": None, "at": 5} for ref in ("idea-" + "0" * 12, "idea-" + "1" * 12))
    points.move(boats, "focus", old, if_rev=0)
    points.move(boats, "focus", new, if_rev=1)
    points.discard(boats, "focus", {**old, "at": 6})
    assert points.of(boats, "focus") == ReturnPoint(2, new, old, can_undo=True)
    points.discard(boats, "focus", old)
    assert points.of(boats, "focus") == ReturnPoint(2, new)


def test_a_report_that_was_deleted_is_still_the_projects_and_says_that_it_is_gone(world, boats):
    ref = wire.source_id(boats, {"kind": "report", "run": world.run_id, "step": "S1"})
    world.opens(boats, ref, 0)
    (world.folder / "S1.md").unlink()
    focus = world.left(boats)["focus"]["point"]
    assert focus["seen"]["coverage"]["state"] == "covered" and focus["now"]["coverage"]["state"] == "missing"
    assert focus["changed"] == "changed"


def test_another_repository_in_the_place_of_a_project_starts_with_nothing(world, boats):
    """The label and the place are used again. The id is not."""
    world.opens(boats, world.question(boats, "How far?"), 0)
    kept = world.kept()
    with world.map.store.db.write() as conn:
        conn.execute("UPDATE map_projects SET mark = 'another directory' WHERE id = ?", (boats,))
    assert world.denied("unplaced", {"op": "return_point", "project": boats})["reason"] == "moved"
    again = world.operate({"op": "enroll", "repository": BOATS, "label": "Paper boats", "anew": True})["project"]["id"]
    assert again != boats and world.left(again)["focus"] == NOTHING
    assert world.kept() == kept


# ── Who may, and what is said of it elsewhere ─────────────────────────────────────────────────────────────────────


def test_only_the_operator_asks_and_no_other_answer_says_where_they_looked(world, boats, capsys):
    branch = world.question(boats, "How far?")
    world.opens(boats, branch, 0)
    every = [step["request"] for step in {step["request"]["op"]: step for step in FIXTURE["exchange"]}.values()]
    assert {asked["op"] for asked in every} == set(return_routes.OPS)
    before = world.kept()
    for asked in every:
        for sent in ({"headers": PAGE}, {"headers": {}, "pane": PANE_OF["rs-dev-a"]}):
            assert branch not in json.dumps(world.denied("not_operator", {**asked, "project": boats}, **sent))
    assert world.kept() == before
    response, text = world.rack.call("GET", "/snapshot", headers=PAGE)
    assert response.status == 200 and branch.encode() not in text
    logged = capsys.readouterr()
    assert branch not in logged.out + logged.err


def test_a_run_that_cannot_be_kept_in_full_leaves_it_open_whether_a_record_changed(world, boats, monkeypatch):
    branch = world.question(boats, "How far?")
    world.opens(boats, branch, 0)
    world.ask("One more?")
    monkeypatch.setattr(store, "MAP_OPERATOR_EVENTS", 0)
    monkeypatch.setattr(store, "MAP_EVENTS_MAX", world.events())
    assert world.left(boats)["focus"]["point"]["changed"] == "unknown"


def test_an_idea_did_not_change_because_its_run_cannot_be_kept_in_full(world, boats, monkeypatch):
    origin = world.run_ref(boats)
    world.select(boats, origin)
    kept = world.map.store.append_event(boats, pin(idea("Would wax help?", origin=origin)))
    world.opens(boats, kept.item["id"], 0)
    world.ask("One more?")
    monkeypatch.setattr(store, "MAP_OPERATOR_EVENTS", 0)
    monkeypatch.setattr(store, "MAP_EVENTS_MAX", world.events())
    assert world.left(boats)["focus"]["point"]["changed"] == "same"


@pytest.mark.parametrize("change", ["DELETE FROM map_return_points", "UPDATE map_return_points SET rev = rev - 1"])
def test_the_file_itself_keeps_the_count_of_the_moves(world, boats, change):
    branch = world.question(boats, "How far?")
    world.opens(boats, branch, 0)
    world.opens(boats, world.run_ref(boats), 1)
    with pytest.raises(sqlite3.IntegrityError), world.map.store.db.write() as conn:
        conn.execute(change)
