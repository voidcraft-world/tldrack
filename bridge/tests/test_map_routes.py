"""`GET` and `POST /map` over real HTTP: who may ask what, what stops a read, and what one selection shows of a project.

The runs are what a real rack keeps of them (`test_map_run_sources.py` `World`), and the repositories are real ones. The store's own
rules are `test_map_store.py`'s, and the shapes `test_map_wire.py`'s."""

import copy
import json
import threading
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from types import MappingProxyType

import pytest
from lead_fakes import Clock
from test_map_run_sources import MERGED, PLAN, plan_with
from test_map_run_sources import World as RunWorld
from test_map_store import git, make_repository
from test_memory_routes import EVIL, LINEAGES, PANE_OF, build_rack, live_rows

from tldrack import main as main_module
from tldrack.decision_secret import SECRET_HEADER
from tldrack.features import PROJECT_MAP
from tldrack.lead.runs import LeadRuns
from tldrack.plans import PlanStore, plan_key
from tldrack.project_map import ops, reads, routes, store, wire
from tldrack.project_map.links import exact_links, to_store
from tldrack.project_map.ops import Op
from tldrack.project_map.run_sources import run_records
from tldrack.rack_db import RackDb

PAGE = {"Origin": "http://127.0.0.1:7791"}
OPERATOR = {**PAGE, SECRET_HEADER: "s" * 43}
BOATS, KITES = "boats-0a0a0a0a", "kites-0b0b0b0b"
#: Words that only a source of the other project, or of a run, has.
SECRET_WORDS = "walrus-ledger"
FIXTURES = Path(__file__).resolve().parents[2] / "schemas/tests/fixtures"
EXCHANGE = json.loads((FIXTURES / "project-map.json").read_text(encoding="utf-8"))["exchange"]
#: One request for each op of the goals (`test_map_goals.py`), of what shows their cases (`test_map_coverage.py`) and of what came against
#: a closed branch (`test_map_revisit.py`), and of what hands a text on (`test_map_proposals.py`, `test_map_plan_handoff.py`)
#: and follows it (`test_map_followup.py`).
_GOALS = [
    step
    for name in ("map-goals", "map-cases", "map-revisit", "map-proposals", "map-handoff", "map-followup")
    for step in json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))["exchange"]
]
GOAL_REQUESTS = list({step["request"]["op"]: step["request"] for step in _GOALS}.values())


class World(RunWorld):
    """A rack with the map on, two repositories, a session in each, and the runs of a real LEAD store."""

    def __init__(self, tmp_path, monkeypatch):
        self.tmp_path, self.clock = tmp_path, Clock()
        self.plans = PlanStore(tmp_path / "plans", clock=self.clock)
        self.rack, self.httpd = build_rack(tmp_path, monkeypatch, plans=self.plans)
        self.rack.switches.save({"set": {PROJECT_MAP: True}})
        self.handler = self.rack.handler
        self.map = self.handler.project_map.rack
        self.runs, self.inbox = self.handler.lead.runs, self.handler.inbox
        for part in (self.runs, self.inbox):
            part._clock = self.clock
        self.map.store.clock = self.clock
        self.folder = tmp_path / "reports"
        self.rows = [
            {"key": BOATS, "label": "boats", "path": str(make_repository(tmp_path / "boats"))},
            {"key": KITES, "label": "kites", "path": str(make_repository(tmp_path / "kites"))},
        ]
        monkeypatch.setattr(self.handler.lead, "_repos", lambda: self.rows)
        self.live = live_rows(tmp_path)
        self.live["rs-dev-a"]["cwd"], self.live["rs-dev-b"]["cwd"] = self.rows[0]["path"], self.rows[1]["path"]
        for name in ("list_tmux_sessions", "read_tmux_sessions"):
            monkeypatch.setattr(main_module, name, lambda: copy.deepcopy(self.live))
        self.run_id = self.start("Fold the boats", repo=BOATS)

    def ask_map(self, request, *, session=None, headers=None, status=200):
        """A request as the rack's page sends it, or as a session's shell does. Its answer is held to the wire."""
        sent = headers if headers is not None else ({} if session else PAGE)
        response, text = self.rack.call("POST", "/map", request, pane=PANE_OF.get(session or ""), headers=sent)
        assert response.status == status, text
        assert response.getheader("Cache-Control") == "no-store"
        reply = json.loads(text)
        return wire.check_reply(request["op"], reply) if status == 200 else reply

    def refused(self, code, request, **more):
        reply = self.ask_map(request, status=wire.MAP_REFUSALS[code], **more)
        wire.check_error_reply(reply)
        assert reply["code"] == code, reply
        return reply

    def operate(self, request, **more):
        return self.ask_map(request, headers=OPERATOR, **more)

    def enroll(self, key=BOATS, label="Paper boats"):
        return self.operate({"op": "enroll", "repository": key, "label": label, "anew": False})["project"]

    def select(self, project, ref, *, known_at=None, **more):
        extra = {name: more.pop(name) for name in ("limit", "rev", "before") if name in more}
        return self.ask_map({"op": "select", "project": project, "ref": ref, "known_at": known_at, **extra}, **more)

    def run_ref(self, project, run_id=None):
        return wire.source_id(project, {"kind": "run", "run": run_id or self.run_id})

    def events(self):
        with self.map.store.db.read() as conn:
            return conn.execute("SELECT COUNT(*) FROM map_events").fetchone()[0]

    def fill(self):
        self.plans.put(PLAN, plan_with("1.1", "1.2"))
        self.report("S1", plan_step="1.1")
        self.step("S2", "1.2 Demo")
        self.close("S2", MERGED)
        self.ask("Which way?", "S1", "S2", answer="Left")
        self.ask("How far?")


@pytest.fixture
def world(tmp_path, monkeypatch):
    built = World(tmp_path, monkeypatch)
    yield built
    built.httpd.shutdown()
    built.httpd.server_close()


@pytest.fixture
def boats(world):
    return world.enroll()["id"]


# ── One bounded run, and what turns it off ────────────────────────────────────────────────────────────────────────


def test_an_enrolled_project_shows_one_run_whose_evidence_can_be_opened_and_nothing_once_it_is_off(world, boats):
    world.fill()
    (row,) = world.ask_map({"op": "runs", "project": boats})["runs"]
    assert (row["run"], row["read"]) == (world.run_id, False)
    page = world.select(boats, row["source"])
    shown = {source["id"]: source for source in page["sources"]}
    assert sorted(record["title"] for record in page["records"]) == ["1.2 Demo", "How far?", "Look into it", "Which way?"]
    assert page["absent"] == [] and page["next_before"] is None
    opened = {}
    for ref in {ref for record in page["records"] for ref in record["evidence"]}:
        reply = world.ask_map({"op": "source", "project": boats, "source": ref})
        assert reply["source"] == shown[ref]
        opened[reply["source"]["locator"]["kind"]] = reply["excerpt"]
    assert opened["report"] == {"text": "What was found.", "cut": False}
    assert opened["decision"] is not None and opened["merge"] is None

    asked = {"op": "select", "project": boats, "ref": row["source"], "known_at": None}
    world.rack.switches.save({"set": {PROJECT_MAP: False}})
    assert "records" not in world.refused("off", asked)
    world.rack.switches.save({"set": {PROJECT_MAP: True}})
    world.operate({"op": "configure", "project": boats, "if_rev": 1, "label": None, "enabled": False})
    world.refused("off", asked)
    assert world.ask_map({"op": "projects"}) == {"projects": []}


def test_what_the_page_shows_of_a_run_is_what_the_run_was_read_as(world, boats):
    world.fill()
    page = world.select(boats, world.run_ref(boats))
    read = run_records(world.runs, world.plans, project=boats, repo=BOATS, run_id=world.run_id, clock=world.clock)
    said = to_store(read, exact_links(read))
    ids = {item["id"] for item in said}
    assert {item["id"] for part in ("sources", "records", "edges") for item in page[part]} == ids
    assert world.events() == len(ids)
    world.clock.now += 3600
    again = world.select(boats, world.run_ref(boats))
    assert world.events() == len(ids), "a run that did not change adds nothing"
    assert {**again, "read_at": None} == {**page, "read_at": None}


def test_a_link_to_a_record_or_a_source_opens_its_run_though_nobody_read_it(world, boats):
    world.fill()
    (row,) = world.ask_map({"op": "runs", "project": boats})["runs"]
    record = row["record"]["id"]
    page = world.select(boats, record)
    landed = next(each for each in page["records"] if each["id"] == record)
    assert landed["title"] == row["record"]["title"] == "1.2 Demo"
    report = wire.source_id(boats, {"kind": "report", "run": world.run_id, "step": "S1"})
    assert report in {source["id"] for source in world.select(boats, report)["sources"]}


def test_a_run_with_no_result_lands_on_its_newest_question_and_an_empty_one_on_nothing(world, boats):
    (row,) = world.ask_map({"op": "runs", "project": boats})["runs"]
    assert row["record"] is None
    world.ask("Which way?")
    world.ask("How far?")
    (row,) = world.ask_map({"op": "runs", "project": boats})["runs"]
    assert row["record"]["title"] == "How far?"
    assert row["record"]["id"] in {record["id"] for record in world.select(boats, row["source"])["records"]}


def test_a_source_says_when_it_moved_on(world, boats):
    path = world.report("S1")
    ref = wire.source_id(boats, {"kind": "report", "run": world.run_id, "step": "S1"})
    first = world.ask_map({"op": "source", "project": boats, "source": ref})
    assert first["source"]["latest"] == first["source"]["revision"]
    path.write_text("Something else.", encoding="utf-8")
    moved = world.ask_map({"op": "source", "project": boats, "source": ref})
    assert moved["source"]["revision"] == first["source"]["revision"] != moved["source"]["latest"]
    assert moved["excerpt"]["text"] == "Something else."
    path.unlink()
    gone = world.ask_map({"op": "source", "project": boats, "source": ref})
    assert gone["excerpt"] is None and gone["source"]["coverage"]["state"] != "covered"


def test_a_long_source_is_cut_and_a_secret_in_it_is_not_shown(world, boats):
    token = "ghp_" + "a1B2" * 9
    world.report("S1", f"token {token}\n" + "word " * 4000)
    ref = wire.source_id(boats, {"kind": "report", "run": world.run_id, "step": "S1"})
    excerpt = world.ask_map({"op": "source", "project": boats, "source": ref})["excerpt"]
    assert excerpt["cut"] and len(excerpt["text"]) == wire.MAP_EXCERPT_MAX and token not in excerpt["text"]


def test_the_history_of_a_record_is_its_projects_alone(world, boats):
    world.fill()
    record = world.ask_map({"op": "runs", "project": boats})["runs"][0]["record"]["id"]
    asked = {"op": "history", "project": boats, "record": record}
    world.refused("unknown_ref", asked)  # nobody opened the run yet, and a history opens none
    world.select(boats, record)
    assert [each["id"] for each in world.ask_map(asked)["records"]] == [record]


def test_each_kind_of_source_shows_its_own_words(world, boats):
    world.fill()
    world.runs.end(world.run_id, "The boats fold.")
    page = world.select(boats, world.run_ref(boats))
    words = {}
    for source in page["sources"]:
        reply = world.ask_map({"op": "source", "project": boats, "source": source["id"]})
        said = reply["excerpt"]["text"] if reply["excerpt"] is not None else None
        words.setdefault(source["locator"]["kind"], set()).add(said)
    assert words == {
        "run": {"The boats fold."},
        "step": {"Do it."},
        "report": {"What was found."},
        "merge": {None},
        "decision": {"Which one?\n\nLeft", "Which one?"},
        "plan_step": {"Do it."},
    }


def test_a_step_that_left_the_plan_and_a_plan_that_is_gone_say_so(world, boats):
    world.fill()
    page = world.select(boats, world.run_ref(boats))
    ref = next(
        each["id"] for each in page["sources"] if each["locator"] == {**each["locator"], "kind": "plan_step", "step": "1.1"}
    )
    asked = {"op": "source", "project": boats, "source": ref}
    world.plans.put(PLAN, plan_with("1.2"))
    left = world.ask_map(asked)
    assert (left["excerpt"], left["source"]["coverage"]["state"]) == (None, "missing")
    world.plans.forget(plan_key(PLAN))
    gone = world.ask_map(asked)
    assert (gone["excerpt"], gone["source"]["coverage"]["state"]) == (None, "unavailable")


def test_the_whole_project_opens_no_run_and_does_not_say_that_it_saw_all(world, boats, monkeypatch):
    assert world.select(boats, None)["records"] == []
    world.fill()
    world.select(boats, world.run_ref(boats))
    monkeypatch.setattr(ops, "run_records", None)
    page = world.select(boats, None)
    assert len(page["records"]) == 4
    looked = {area["kind"]: (area["state"], area["reason"]) for area in page["coverage"]}
    assert looked["report"] == ("partial", "older_unread") and looked["file"] == ("unavailable", "not_checked")


# ── Pages ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_pages_of_a_selection_are_of_the_revision_of_the_first(world, boats):
    world.fill()
    ref = world.run_ref(boats)
    whole = world.select(boats, ref)
    first = world.select(boats, ref, limit=3)
    world.ask("One more?")
    world.select(boats, ref)  # which stores the new one
    rest = world.select(boats, ref, limit=3, rev=first["rev"], before=first["next_before"])
    assert [each["id"] for each in (*first["records"], *rest["records"])] == [each["id"] for each in whole["records"]]
    assert rest["next_before"] is None and rest["rev"] == first["rev"] == whole["rev"]
    left_out = {each["id"] for each in whole["records"]} - {each["id"] for each in rest["records"]}
    assert {each["id"] for each in rest["absent"]} <= left_out, "what another page has is said to be elsewhere"
    world.refused("ahead", {"op": "select", "project": boats, "ref": ref, "known_at": None, "rev": 10_000})


def test_a_view_of_the_past_reads_no_run(world, boats, monkeypatch):
    world.fill()
    ref = world.run_ref(boats)
    first = world.select(boats, ref)
    known_at = int(world.clock.now)
    world.clock.now += 60
    world.ask("One more?")
    monkeypatch.setattr(ops, "run_records", None)
    past = world.select(boats, ref, known_at=known_at)
    assert [each["id"] for each in past["records"]] == [each["id"] for each in first["records"]]
    world.refused("unknown_ref", {"op": "select", "project": boats, "ref": ref, "known_at": known_at - 3600})


def test_the_pages_of_the_runs_stay_when_another_run_starts(world, boats):
    for title in ("Second", "Third"):
        world.clock.now += 60
        world.start(title, repo=BOATS)
    first = world.ask_map({"op": "runs", "project": boats, "limit": 2})
    assert [row["title"] for row in first["runs"]] == ["Third", "Second"]
    world.clock.now += 60
    world.start("Fourth", repo=BOATS)
    rest = world.ask_map({"op": "runs", "project": boats, "limit": 2, "before": first["next_before"]})
    assert [row["title"] for row in rest["runs"]] == ["Fold the boats"] and rest["next_before"] is None
    world.refused("unknown_ref", {"op": "runs", "project": boats, "before": "src-" + "0" * 16})


# ── A search ──────────────────────────────────────────────────────────────────────────────────────────────────────


def search(project, text, **more):
    return {"op": "search", "project": project, "text": text, "known_at": None, **more}


def test_a_search_finds_every_word_in_what_was_read_and_says_what_was_not(world, boats):
    world.fill()
    first = world.run_id
    unread = world.ask_map(search(boats, "way"))
    assert (unread["records"], unread["unread"]) == ([], 1)
    world.select(boats, world.run_ref(boats, first))
    world.clock.now += 60
    world.start("Second", repo=BOATS)
    found = world.ask_map(search(boats, "LEFT which"))
    assert [each["title"] for each in found["records"]] == ["Which way?"]
    assert (found["unread"], found["next_before"]) == (1, None)
    assert world.ask_map(search(boats, "way far"))["records"] == [], "every word is in one record"


def test_a_search_goes_on_from_where_it_looked(world, boats, monkeypatch):
    world.fill()
    world.select(boats, world.run_ref(boats))
    monkeypatch.setattr(wire, "MAP_SEARCH_LOOK_MAX", 1)
    titles, page, more = [], world.ask_map(search(boats, "way")), 0
    while page["next_before"] is not None:
        titles += [each["title"] for each in page["records"]]
        page = world.ask_map(search(boats, "way", rev=page["rev"], before=page["next_before"]))
        more += 1
    titles += [each["title"] for each in page["records"]]
    assert titles == ["Which way?"] and more == 3


# ── Two projects ──────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def two(world, boats):
    """Two projects whose runs have the same step ids, plan and titles. What only the second one says is SECRET_WORDS."""
    kites = world.enroll(KITES, "Kite shop")["id"]
    world.fill()
    first = world.run_id
    world.clock.now += 60
    world.run_id = world.start(f"Kites {SECRET_WORDS}", repo=KITES)
    world.report("S1", f"Found {SECRET_WORDS}.", plan_step="1.1")
    world.ask(f"Which {SECRET_WORDS}?", "S1")
    return boats, kites, first, world.run_id


def test_the_same_names_in_two_projects_have_ids_of_their_own_and_never_meet(world, two):
    boats, kites, first, second = two
    ours, theirs = world.select(boats, world.run_ref(boats, first)), world.select(kites, world.run_ref(kites, second))
    ids = [{item["id"] for part in ("sources", "records", "edges") for item in page[part]} for page in (ours, theirs)]
    assert not ids[0] & ids[1]
    assert SECRET_WORDS not in json.dumps(ours) and SECRET_WORDS in json.dumps(theirs)
    assert SECRET_WORDS not in json.dumps(world.ask_map({"op": "runs", "project": boats}))
    assert world.ask_map(search(boats, SECRET_WORDS))["records"] == []


def test_an_id_of_another_project_is_as_unknown_as_one_that_never_was(world, two):
    boats, kites, _first, second = two
    page = world.select(kites, world.run_ref(kites, second))
    record, source = page["records"][0]["id"], page["sources"][0]["id"]
    nowhere = "src-" + "0" * 16
    for op, name, ref in (
        ("select", "ref", record),
        ("select", "ref", source),
        ("select", "ref", world.run_ref(boats, second)),
        ("source", "source", source),
        ("history", "record", record),
        ("runs", "before", source),
    ):
        more = {"known_at": None} if op == "select" else {}
        got = world.refused("unknown_ref", {"op": op, "project": boats, name: ref, **more})
        assert got == world.refused("unknown_ref", {"op": "source", "project": boats, "source": nowhere})


def test_a_run_that_recorded_no_repository_is_nobodys(world, boats):
    loose = world.start("Loose", repo=None)
    assert [row["run"] for row in world.ask_map({"op": "runs", "project": boats})["runs"]] == [world.run_id]
    world.refused("unknown_ref", {"op": "select", "project": boats, "ref": world.run_ref(boats, loose), "known_at": None})


# ── Who asks ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_session_reads_the_project_that_it_works_in_and_learns_of_no_other(world, two):
    boats, kites, first, second = two
    assert [each["id"] for each in world.ask_map({"op": "projects"}, session="rs-dev-a")["projects"]] == [boats]
    assert [each["id"] for each in world.ask_map({"op": "projects"}, session="rs-dev-b")["projects"]] == [kites]
    assert world.ask_map({"op": "projects"}, session="rs-dev-d")["projects"] == []
    assert world.select(boats, world.run_ref(boats, first), session="rs-dev-a")["records"]
    asked = {"op": "select", "project": kites, "ref": world.run_ref(kites, second), "known_at": None}
    other = world.refused("unknown_project", asked, session="rs-dev-a")
    nowhere = world.refused("unknown_project", {**asked, "project": "prj-" + "0" * 12}, session="rs-dev-a")
    assert other == nowhere
    # Nor does it matter that the pane also has the page's origin: the pane is who asks.
    assert other == world.refused("unknown_project", asked, session="rs-dev-a", headers=PAGE)


def test_a_worktree_of_the_repository_is_in_its_project(world, boats, tmp_path):
    git("worktree", "add", "-q", str(tmp_path / "tree"), "-b", "side", cwd=tmp_path / "boats")
    world.live["rs-dev-d"]["cwd"] = str(tmp_path / "tree")
    assert [each["id"] for each in world.ask_map({"op": "projects"}, session="rs-dev-d")["projects"]] == [boats]


def test_a_reader_is_the_page_or_a_live_pane(world, boats):
    asked = {"op": "runs", "project": boats}
    world.refused("no_session", asked, headers={})
    world.refused("no_session", asked, headers={"X-VC-Pane": "%99"})
    world.refused("no_session", asked, headers={**PAGE, "X-VC-Pane": "%99"})
    response, text = world.rack.call("GET", "/map", headers={"Sec-Fetch-Site": "same-origin", "Host": "127.0.0.1:7791"})
    assert response.status == 200 and json.loads(text)["projects"][0]["id"] == boats


def test_what_changes_a_project_takes_the_operators_secret(world, boats):
    changes = (
        {"op": "enrolled"},
        {"op": "enroll", "repository": KITES, "label": "Kites", "anew": False},
        {"op": "configure", "project": boats, "if_rev": 1, "label": "Mine", "enabled": None},
        {"op": "reconcile", "project": boats, "if_rev": 1, "repository": KITES},
    )
    for asked in changes:
        for headers in (PAGE, {SECRET_HEADER: "s" * 43}, {**PAGE, SECRET_HEADER: "wrong"}):
            world.refused("not_operator", asked, headers=headers)
        world.refused("not_operator", asked, session="rs-dev-a")
    (project,) = world.operate({"op": "enrolled"})["projects"]
    assert (project["label"], project["rev"]) == ("Paper boats", 1)


@pytest.mark.parametrize("name", ["actor", "author", "lineage", "session", "pane", "path", "repo"])
def test_a_request_never_says_who_asks_or_where(world, boats, name):
    asked = {"op": "runs", "project": boats, name: LINEAGES["rs-dev-a"]}
    assert LINEAGES["rs-dev-a"] not in json.dumps(world.refused("invalid", asked))


def test_another_site_and_another_host_are_refused_before_the_map(world, boats, monkeypatch):
    monkeypatch.setattr(world.handler.project_map, "answer", None)
    body = {"op": "projects"}
    for method, sent in (("GET", None), ("POST", body)):
        for headers in (EVIL, {"Host": "evil.example"}, {**EVIL, SECRET_HEADER: "s" * 43}):
            response, text = world.rack.call(method, "/map", sent, headers=headers)
            assert response.status == 403 and b"Paper boats" not in text
    response, _text = world.rack.call("GET", "/map", headers={"Sec-Fetch-Site": "cross-site"})
    assert response.status == 403
    response, _text = world.rack.call("OPTIONS", "/map", headers={**PAGE, "Access-Control-Request-Method": "POST"})
    allowed = {each.strip() for each in response.getheader("Access-Control-Allow-Headers").split(",")}
    assert SECRET_HEADER in allowed


# ── What is not asked right ───────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "raw",
    [b"", b"walrus", b"[]", b"null", b'{"op":"walrus"}', b'{"op":"projects","op":"runs"}', b'{"op":7}', b"\xff\xfe"]
    + [b'{"op":"projects","pad":"' + b"a" * wire.MAP_BODY_MAX_BYTES + b'"}'],
)
def test_a_body_that_is_no_request_is_invalid_and_is_not_quoted(world, raw):
    response, text = world.rack.call("POST", "/map", raw=raw, headers=PAGE)
    reply = json.loads(text)
    wire.check_error_reply(reply)
    assert (response.status, reply["code"]) == (400, "invalid") and "walrus" not in reply["error"]


def test_a_get_says_nothing_in_its_url(world, boats):
    response, text = world.rack.call("GET", f"/map?project={boats}", headers=PAGE)
    assert (response.status, json.loads(text)["code"]) == (400, "invalid") and boats.encode() not in text


def test_what_the_wire_knows_and_this_bridge_does_not_do_yet_is_unsupported(world, boats, monkeypatch):
    assert set(routes.OPS) >= set(wire.MAP_OPS)
    without = routes.registry({**routes.MODULES, "idea": {}})
    monkeypatch.setattr(world.handler.project_map, "ops", without)
    waiting = {step["request"]["op"]: step["request"] for step in EXCHANGE if step["request"]["op"] not in without}
    assert set(waiting) == {"pin", "propose", "decide", "edit"}
    for asked in waiting.values():
        world.refused("unsupported", asked, headers=OPERATOR)
    assert world.events() == 0


# ── Off ───────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_while_it_is_off_nothing_is_opened_for_any_op(world, boats, monkeypatch):
    world.fill()
    world.rack.switches.save({"set": {PROJECT_MAP: False}})
    every = [
        {"op": "projects"},
        {"op": "enrolled"},
        {"op": "enroll", "repository": KITES, "label": "Kites", "anew": False},
        {"op": "configure", "project": boats, "if_rev": 1, "label": None, "enabled": True},
        {"op": "reconcile", "project": boats, "if_rev": 1, "repository": BOATS},
        {"op": "runs", "project": boats},
        {"op": "select", "project": boats, "ref": world.run_ref(boats), "known_at": None},
        {"op": "source", "project": boats, "source": world.run_ref(boats)},
        {"op": "tree", "project": boats, "ref": "result-" + "0" * 12, "known_at": None},
        {"op": "tried", "project": boats, "ref": "result-" + "0" * 12, "known_at": None, "rev": 1},
        {"op": "history", "project": boats, "record": "result-" + "0" * 12},
        {"op": "card", "project": boats, "card": "result-" + "0" * 12},
        {"op": "session", "project": boats, "card": "result-" + "0" * 12},
        {"op": "words", "project": boats, "source": world.run_ref(boats)},
        {"op": "cards", "project": boats, "title": None, "evidence": None, "since": None, "until": None},
        search(boats, "way"),
        *({"op": op, "project": boats} for op in ("trial", "begin_trial", "trial_batch", "withdraw_trial")),
        {"op": "allow_replies", "project": boats, "on": True},
        {"op": "pilot_summary", "project": boats, "begun": 1},
        {"op": "compare_briefs", "project": boats, "begun": 1, "on": True},
        {"op": "sample_followup", "project": boats, "begun": 1},
        {"op": "rate_result", "project": boats, "begun": 1, "press": "press-01", "record": "result-" + "0" * 12}
        | {"rating": None, "changed": None},
        {"op": "record_exposure", "project": boats, "begun": 1, "press": "press-01", "case": "result-" + "0" * 12}
        | {"view": "card", "seconds": 1, "opens": 0, "chosen_after": None},
        {"op": "return_point", "project": boats},
        {"op": "changes_since", "project": boats},
        {"op": "remember_focus", "project": boats, "if_rev": 0, "ref": world.run_ref(boats), "rev": 1, "known_at": None},
        {"op": "acknowledge_through", "project": boats, "if_rev": 0, "through": 1},
        *({"op": f"{name}_return", "project": boats, "point": "focus", "if_rev": 0} for name in ("undo", "clear", "forget")),
        *({"op": name, "project": boats} for name in ("digest", "allocate_slots")),
        {"op": "mark_seen", "project": boats, "card": "result-" + "0" * 12, "rev": 1},
        {"op": "digest_limit", "limit": 3},
        {"op": "next_questions", "project": boats},
        {"op": "near", "path": "fold.py"},
        {"op": "recall", "text": "fold", "kind": "all", "related": True},
        {"op": "review"},
        {"op": "links", "project": boats, "record": "result-" + "0" * 12, "dismissed": False},
        {
            "op": "correct_link",
            "project": boats,
            "record": "result-" + "0" * 12,
            "link": "0" * 64,
            "action": "reject",
            "if_event": 0,
            "press": "press-01",
        },
        {"op": "features", "project": boats},
        {"op": "preview_features", "project": boats, "if_version": 0, "features": [], "overrides": []},
        {"op": "project_direction", "project": boats},
        {"op": "feature_history", "project": boats, "feature": None},
        {"op": "timeline_at", "project": boats, "feature": None, "cutoff": None, "known_at": None, "ref": None, "file": None},
        {"op": "commit_features", "press": "press-01", "project": boats, "if_version": 0, "features": [], "overrides": []},
        *GOAL_REQUESTS,
        {
            "op": "preview_erase",
            **(words := {"project": boats, "ref": "idea-" + "1" * 12, "part": None, "rev": None, "field": "title"}),
        },
        {"op": "erase_text", "press": "press-01", **words, "key": "sha256:" + "1" * 64, "others": None},
        {"op": "older_texts", "project": boats, "refs": ["idea-" + "1" * 12]},
        {"op": "playbook_choices", "project": boats},
        {
            "op": "prepare_playbook_draft",
            "project": boats,
            "proposal": "proposal-" + "1" * 12,
            "version": 1,
            "choice": "sha256:" + "2" * 64,
        },
        *({"op": op, "project": boats, "handle": "1" * 32} for op in ("playbook_receipt", "submit_playbook_draft")),
        {
            "op": "remove_idea_link",
            "project": boats,
            "idea": "idea-" + "1" * 12,
            "if_rev": 1,
            "press": "press-01",
            "link": "sha256:" + "1" * 64,
        },
        {"op": "idea_links", "project": boats, "idea": "idea-" + "1" * 12},
        {
            "op": "link_idea",
            "project": boats,
            "idea": "idea-" + "1" * 12,
            "if_rev": 1,
            "press": "press-01",
            "goal": "goal-" + "2" * 12,
            "goal_rev": 2,
        },
        {
            "op": "attach_finding",
            "project": boats,
            "idea": "idea-" + "1" * 12,
            "if_rev": 1,
            "press": "press-01",
            "finding": "f-" + "3" * 12,
        },
        *(step["request"] for step in EXCHANGE if step["request"]["op"] in ("pin", "propose", "decide", "edit")),
    ]
    assert {asked["op"] for asked in every} == set(routes.OPS)

    def opened(*_args, **_named):
        raise AssertionError("a source was opened")

    monkeypatch.setattr(RackDb, "read", opened)
    monkeypatch.setattr(RackDb, "write", opened)
    monkeypatch.setattr(PlanStore, "get", opened)
    monkeypatch.setattr(world.handler.lead, "_repos", opened)
    for asked in every:
        assert PROJECT_MAP not in json.dumps(world.refused("off", asked, headers=OPERATOR))


def test_a_switch_that_goes_off_while_a_run_is_read_stops_it_there(world, boats, monkeypatch):
    world.fill()

    def read_and_off(*args, **named):
        found = run_records(*args, **named)
        world.rack.switches.save({"set": {PROJECT_MAP: False}})
        return found

    monkeypatch.setattr(ops, "run_records", read_and_off)
    world.refused("off", {"op": "select", "project": boats, "ref": world.run_ref(boats), "known_at": None})
    assert world.events() == 0, "and nothing of it is kept"


def test_a_project_that_goes_off_before_a_report_is_opened_shows_none_of_it(world, boats, monkeypatch):
    world.report("S1", SECRET_WORDS)
    ref = wire.source_id(boats, {"kind": "report", "run": world.run_id, "step": "S1"})
    kept = world.map.store.append_events

    def keep_and_off(*args):
        done = kept(*args)
        world.map.store.change_project(boats, if_rev=1, enabled=False)
        return done

    monkeypatch.setattr(world.map.store, "append_events", keep_and_off)
    monkeypatch.setattr(reads, "report_bytes", None)
    assert SECRET_WORDS not in json.dumps(world.refused("off", {"op": "source", "project": boats, "source": ref}))


def test_a_read_that_ends_after_the_switch_went_off_is_not_given(world, boats, monkeypatch):
    found = world.map.index.landing

    def land_and_off(self, *args):
        world.rack.switches.save({"set": {PROJECT_MAP: False}})
        return found(*args)

    monkeypatch.setattr(type(world.map.index), "landing", land_and_off)
    world.refused("off", {"op": "runs", "project": boats})


# ── Where a project is ────────────────────────────────────────────────────────────────────────────────────────────


def test_a_project_whose_repository_is_not_served_says_why_until_the_operator_says_where_it_is(world, boats):
    served, world.rows = world.rows, world.rows[1:]
    asked = {"op": "runs", "project": boats}
    reply = world.refused("unplaced", asked)
    assert reply["reason"] == "not_served" and str(world.tmp_path) not in json.dumps(reply)
    (project,) = world.operate({"op": "enrolled"})["projects"]
    assert (project["standing"], project["enabled"]) == ("not_served", True)
    assert world.refused("unplaced", {"op": "enroll", "repository": BOATS, "label": "Again", "anew": False}, headers=OPERATOR)
    world.rows = served
    moved = world.operate({"op": "reconcile", "project": boats, "if_rev": 1, "repository": BOATS})["project"]
    assert (moved["standing"], moved["repository"]) == (None, BOATS)
    assert world.ask_map(asked)["runs"]


def test_settings_are_changed_at_the_revision_that_was_read(world, boats):
    renamed = world.operate({"op": "configure", "project": boats, "if_rev": 1, "label": "Boats", "enabled": None})["project"]
    assert (renamed["label"], renamed["rev"], renamed["enabled"]) == ("Boats", 2, True)
    stale = world.refused(
        "stale_rev", {"op": "configure", "project": boats, "if_rev": 1, "label": None, "enabled": False}, headers=OPERATOR
    )
    assert stale["current"] == renamed
    listed = world.operate({"op": "enrolled"})
    assert listed["repositories"] == [{"key": BOATS, "label": "boats"}, {"key": KITES, "label": "kites"}]
    assert str(world.tmp_path) not in json.dumps(listed)


# ── Faults, and what the map leaves alone ─────────────────────────────────────────────────────────────────────────


def test_a_fault_says_nothing_of_what_was_read_and_neither_does_the_log(world, boats, monkeypatch, capsys):
    def broken(*_args, **_named):
        raise ValueError(SECRET_WORDS)

    monkeypatch.setattr(ops, "run_records", broken)
    reply = world.ask_map({"op": "select", "project": boats, "ref": world.run_ref(boats), "known_at": None}, status=500)
    assert reply == {"ok": False, "error": routes.FAULT}
    logged = capsys.readouterr()
    assert SECRET_WORDS not in logged.out + logged.err and "map: select: ValueError" in logged.err


def test_a_full_project_shows_what_it_has_and_says_that_it_is_not_all(world, boats, monkeypatch):
    world.report("S1")
    ref = world.run_ref(boats)
    had = world.select(boats, ref)
    world.report("S2", title="Look again")
    monkeypatch.setattr(store, "MAP_OPERATOR_EVENTS", 0)
    monkeypatch.setattr(store, "MAP_EVENTS_MAX", world.events())
    now = world.select(boats, ref)
    assert [each["id"] for each in now["records"]] == [each["id"] for each in had["records"]]
    assert {area["state"] for area in now["coverage"]} <= {"partial", "unavailable"}
    late = wire.source_id(boats, {"kind": "report", "run": world.run_id, "step": "S2"})
    world.refused("full", {"op": "source", "project": boats, "source": late})


def test_the_rack_asks_the_map_nothing(world, boats, monkeypatch):
    """No snapshot, no event and no end of a run reads the map or leaves something in it, and it starts no thread."""
    world.fill()
    said = []
    connection = RackDb._connection

    @contextmanager
    def traced(self):
        with connection(self) as conn:
            conn.set_trace_callback(said.append)
            yield conn

    monkeypatch.setattr(RackDb, "_connection", traced)
    before = {thread.name for thread in threading.enumerate()}
    world.runs.end(world.run_id, "Done.")
    response, text = world.rack.call("GET", "/snapshot", headers=PAGE)
    assert response.status == 200 and b"Paper boats" not in text and boats.encode() not in text
    stream = HTTPConnection("127.0.0.1", world.rack.port, timeout=5)
    stream.request("GET", "/events", headers=PAGE)
    answer = stream.getresponse()
    first = next(line for line in iter(answer.readline, b"") if line.startswith(b"data:"))
    stream.close()
    assert b"sessions" in first and b"Paper boats" not in first and boats.encode() not in first
    assert said, "the trace hears the rack's own database"
    assert not [each for each in said if "map_" in each]
    named = {thread.name for thread in threading.enumerate()} - before
    assert not [name for name in named if "map" in name.lower()]
    assert world.events() == 0
    world.select(boats, world.run_ref(boats))
    assert world.events() > 0 and [each for each in said if "map_" in each]


# ── The registry ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_every_part_of_the_map_has_its_line_and_two_of_them_cannot_have_one_op():
    waiting = {part for part, ops in routes.MODULES.items() if not ops}
    assert waiting == {"batch_history"}
    with pytest.raises(ValueError, match="two ops"):
        routes.registry({**routes.MODULES, "tree": {"select": routes.OPS["select"]}})
    with pytest.raises(ValueError, match="nobody may ask"):
        routes.registry({"tree": {"tree": Op("anybody", dict, dict, dict)}})
    with pytest.raises(ValueError, match="who asks"):
        routes.registry({"card": {"pin": Op("reader", dict, dict, dict)}})


def test_a_part_that_comes_later_is_guarded_like_every_other_with_no_change_here(world, boats):
    def parse(said):
        if set(said) != {"op", "project"}:
            raise wire.MapInvalid("request", "has a project")
        return said

    tree = Op("reader", parse, lambda call, asked: {"tree": call.project.label}, lambda reply: reply)
    held = MappingProxyType({**routes.MODULES, "tree": {"tree": tree}})
    answers = routes.MapRoutes(world.map, log=lambda _line: None, ops=routes.registry(held))
    page = routes.Caller(not_operator="no secret", page=True)
    assert answers.answer({"op": "tree", "project": boats}, lambda: page) == (200, {"tree": "Paper boats"})
    assert answers.answer({"op": "tree"}, lambda: page)[0] == 400
    assert answers.answer({"op": "tree", "project": "prj-" + "0" * 12}, lambda: page)[0] == 422
    assert answers.answer({"op": "tree", "project": boats}, lambda: routes.Caller(not_operator="no"))[0] == 403


def test_a_part_that_a_session_writes_through_knows_it_by_its_lineage_and_says_what_is_wrong(world, boats):
    def propose(call, asked):
        if asked["title"] == "wrong":
            raise wire.MapInvalid("record.origin", "is malformed")
        return {"actor": call.caller.actor()}

    note = Op("session", dict, propose, lambda reply: reply)
    answers = routes.MapRoutes(world.map, log=lambda _line: None, ops={"note": note})
    asked = {"op": "note", "project": boats, "title": "right"}
    named = {"pane": True, "session": "rs-dev-a", "directory": world.rows[0]["path"]}
    session = routes.Caller("no secret", lineage=LINEAGES["rs-dev-a"], **named)
    actor = {"kind": "session", "lineage": LINEAGES["rs-dev-a"], "name": "rs-dev-a"}
    assert answers.answer(asked, lambda: session) == (200, {"actor": actor})
    status, reply = answers.answer({**asked, "title": "wrong"}, lambda: session)
    assert (status, reply["code"], reply["error"]) == (400, "invalid", "record.origin is malformed")
    status, reply = answers.answer(asked, lambda: routes.Caller("no secret", **named))
    assert (status, reply["code"]) == (403, "no_session")


def test_with_no_worktree_plugin_a_project_is_unplaced_and_none_can_be_enrolled(world, boats):
    world.rows = None
    assert world.refused("unplaced", {"op": "runs", "project": boats})["reason"] == "unavailable"
    asked = {"op": "enroll", "repository": KITES, "label": "Kites", "anew": False}
    assert world.refused("unplaced", asked, headers=OPERATOR)["reason"] == "unavailable"
    assert world.operate({"op": "enrolled"})["repositories"] == []


def test_a_run_store_that_only_reads_is_what_the_map_has(world):
    assert isinstance(world.map.runs, LeadRuns) and world.map.runs is not world.runs
