"""What is worth reading today (`project_map/digest.py`, `digest_routes.py`): the exchange that the browser reads too, and the ops over
real HTTP on a rack with two projects.

`World` is `test_map_routes.py`'s, whose cards are put in its store as the turn that wrote each would leave it. The turns that really run
are `test_turn_result.py`'s. A bridge that starts again, or another tab, is a second store on the same file."""

import copy
import dataclasses
import json
import threading
import time
from calendar import timegm
from pathlib import Path

import pytest
from test_map_card_links import Talk
from test_map_routes import KITES, OPERATOR, PAGE, World, search
from test_map_run_sources import MERGED
from test_map_store import BRIDGE, DIGEST, edge, fact, idea, pin, read, result, source
from test_map_store import OPERATOR as THE_OPERATOR
from test_map_visibility import Rack as Seen
from test_memory_routes import LINEAGES, PANE_OF

from tldrack import transcript
from tldrack.features import PROJECT_MAP, QUIET_TURNS
from tldrack.project_map import cards, digest, digest_routes, routes, wire
from tldrack.project_map.access import Caller
from tldrack.project_map.store import MapEvent, MapStore
from tldrack.quiet_turns import QUIET_ROUTE
from tldrack.rack_db import RackDb

FIXTURE = json.loads((Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/map-digest.json").read_text(encoding="utf-8"))
EXCHANGE = {step["note"]: step for step in FIXTURE["exchange"]}
HEAD = "a" * 40
DAY = 24 * 60 * 60


# ── The wire ──────────────────────────────────────────────────────────────────────────────────────────────────────


def check_reply(op, status, reply):
    return digest_routes.OPS[op].check(reply) if status == 200 else wire.check_error_reply(reply)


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
        return digest_routes.check_digest_request(root["it"])
    return check_reply(step["request"]["op"], step["status"], root["it"])


@pytest.mark.parametrize("step", FIXTURE["exchange"], ids=lambda step: step["note"])
def test_reads_the_exchange(step):
    assert digest_routes.check_digest_request(copy.deepcopy(step["request"])) == step["request"]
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


class Asks:
    """The operator's page, on a rack of the map."""

    def today(self, request, *, status=200, **more):
        response, text = self.rack.call("POST", "/map", request, **{"headers": OPERATOR, **more})
        assert response.status == status, text
        assert response.getheader("Cache-Control") == "no-store"
        reply = json.loads(text)
        check_reply(request["op"], status, copy.deepcopy(reply))
        return reply

    def digest(self, project):
        return self.today({"op": "digest", "project": project})

    def press(self, project):
        return self.today({"op": "allocate_slots", "project": project})

    def limit(self, limit):
        assert self.today({"op": "digest_limit", "limit": limit}) == {"ok": True, "limit": limit}

    def sees(self, project, card, rev=None):
        rev = rev or self.digest(project)["rev"]
        return self.today({"op": "mark_seen", "project": project, "card": card, "rev": rev})

    def table(self, name):
        with self.map.store.db.read() as conn:
            return [tuple(row) for row in conn.execute(f"SELECT * FROM {name}")]

    def used(self):
        return sum(used for _day, used in self.table("map_digest_days"))


class Rack(Asks, World):
    made = 0

    def write(
        self, project, title, changes="Which fold is sold", *, evidence=(), revision=None, subject=None, by="rs-dev-a", **said
    ):
        """The card that a turn of its own leaves, and its id."""
        self.made += 1
        now = int(self.clock.now)
        turn = source(project, {"kind": "turn", "conversation": LINEAGES[by], "turn": f"turn-{self.made}"}, title="A turn")
        after = {"decision": "What to fold next", "changes": changes, "unless": None} if changes else None
        card = {"standing": "provisional", "how": "By hand.", "next": after}
        scope = {"paths": [], "revision": revision, "conditions": None} if revision else None
        actor = {"kind": "session", "lineage": LINEAGES[by], "name": by}
        more = {"proof": {"kind": "claim", "pr": None}, "card": card, "scope": scope, "actor": actor, "effective_at": now}
        what = result(title, turn["id"], *evidence, **{**more, **said})
        subject = subject or f"result-{self.made:012x}"
        event = MapEvent("result", what, actor, subject=subject, if_rev=0, press=f"card-{self.made:08}", asked=title)
        self.map.store.append_events(project, [read("source", turn), event])
        return subject

    def read_report(self, project, step, revision=DIGEST, **more):
        """The report of a step of the run, as the bridge read it, by its id."""
        if step not in {row["step_id"] for row in self.runs.steps(self.run_id)}:
            self.step(step, "Fold the hulls")
        what = source(project, {"kind": "report", "run": self.run_id, "step": step}, revision=revision, **more)
        self.map.store.append_event(project, read("source", what))
        return what["id"]

    def keep(self, project, title="Would wax help?", **more):
        self.made += 1
        return self.map.store.append_event(project, pin(idea(title, **more), press=f"idea-{self.made:08}")).item["id"]

    def changes(self, project, ref, **more):
        """The operator says an idea anew."""
        self.made += 1
        now = self.map.store.read_as_of(project).items([ref])[ref]
        said = {name: value for name, value in now.items() if name not in ("rev", "observed_at")}
        self.map.store.append_event(project, pin({**said, **more}, press=f"idea-{self.made:08}", subject=ref, if_rev=now["rev"]))

    def joins(self, project, relation, start, end, **more):
        self.map.store.append_event(project, read("edge", edge(relation, start, end, **more)))

    def another(self):
        """A second bridge on the same file: what a tab, or one that starts now, is answered by."""
        again = MapStore(RackDb(self.map.store.db.path), self.map.store.served, clock=self.clock)
        answers = routes.MapRoutes(dataclasses.replace(self.map, store=again), log=lambda _line: None)
        return lambda op, project: answers.answer({"op": op, "project": project}, lambda: Caller(not_operator=None, page=True))[1]


@pytest.fixture
def world(tmp_path, monkeypatch):
    built = Rack(tmp_path, monkeypatch)
    yield built
    built.httpd.shutdown()
    built.httpd.server_close()


@pytest.fixture
def boats(world):
    return world.enroll()["id"]


def ids(reply):
    return [entry["card"]["id"] for entry in reply["entries"]]


def why(reply):
    return [(entry["why"]["kind"], entry["why"]["text"], entry["why"]["ref"]) for entry in reply["entries"]]


# ── A day has so many ─────────────────────────────────────────────────────────────────────────────────────────────


def test_of_four_cards_three_are_shown_and_the_fourth_is_found_like_every_other(world, boats):
    four = []
    for number in range(4):
        world.clock.now += 60
        four.append(world.write(boats, f"Hull {number}", f"Decision {number}"))
    events = world.events()
    reply = world.press(boats)
    assert ids(reply) == [four[3], four[2], four[1]], "the newest first"
    assert why(reply)[0] == ("trade_off", "Decision 3", None)
    assert reply["limit"] == 3 and world.press(boats) == world.digest(boats) == reply
    assert world.events() == events, "a receipt is no event of the project"
    listed = world.rack.call(
        "POST",
        "/map",
        {"op": "cards", "project": boats, "title": None, "evidence": None, "since": None, "until": None},
        headers=PAGE,
    )
    assert {row["id"] for row in cards.check_cards_reply(json.loads(listed[1]))["cards"]} == set(four)
    assert [each["id"] for each in world.ask_map(search(boats, "hull 0"))["records"]] == [four[0]]


def test_looking_takes_no_slot_and_keeps_nothing(world, boats):
    world.write(boats, "Which hull")
    for _ in range(3):
        reply = world.digest(boats)
    assert reply["entries"] == [] and set(reply) == {"project", "rev", "day", "limit", "entries"}
    world.rack.call("GET", "/map", headers=PAGE)
    assert world.table("map_digest_receipts") == world.table("map_digest_days") == []


def test_tabs_that_press_at_once_take_no_more_than_the_day_has(world, boats):
    kites = world.enroll(KITES, "Kites")["id"]
    for number in range(4):
        world.write(boats, f"Hull {number}", f"Decision {number}")
        world.write(kites, f"Tail {number}", f"Decision {number}", by="rs-dev-b")
    start, replies = threading.Barrier(6), []

    def press(project):
        ask = world.another()
        start.wait(5)
        replies.append((project, ask("allocate_slots", project)))

    tabs = [threading.Thread(target=press, args=(project,)) for project in (boats, kites) * 3]
    for tab in tabs:
        tab.start()
    for tab in tabs:
        tab.join(20)
    assert len(replies) == 6 and all("entries" in reply for _project, reply in replies)
    assert len(ids(world.digest(boats))) + len(ids(world.digest(kites))) == 3 == world.used()


def test_two_projects_with_the_same_ids_share_the_count_and_nothing_else(world, boats):
    kites = world.enroll(KITES, "Kite shop")["id"]
    same = "result-00000000beef"
    for project, word, by in ((boats, "hull", "rs-dev-a"), (kites, "walrus", "rs-dev-b")):
        world.write(project, f"Which {word}", f"The {word}", subject=same, by=by)
        world.write(project, f"Another {word}", f"The other {word}", by=by)
    assert len(ids(world.press(kites))) == 2
    world.sees(kites, same)
    reply = world.press(boats)
    assert len(reply["entries"]) == 1 and world.used() == 3
    text = json.dumps([reply, world.digest(boats)])
    for other in (kites, "Kite shop", "walrus", "tail", LINEAGES["rs-dev-b"], "used"):
        assert other not in text
    assert all(entry["seen_at"] is None for entry in reply["entries"]), "seen in one project is not seen in the other"
    assert [row[0] for row in world.table("map_digest_days")] == [reply["day"]], "what is shared is a date and a number"


def test_a_bridge_that_starts_again_knows_the_day(world, boats):
    world.limit(1)
    first, second = world.write(boats, "Which hull", "One"), world.write(boats, "Which sail", "Two")
    shown = world.press(boats)
    world.sees(boats, ids(shown)[0])
    again = world.another()
    assert again("digest", boats) == again("allocate_slots", boats) == world.digest(boats)
    assert len(ids(shown)) == 1 and set(ids(shown)) < {first, second}
    assert again("digest", boats)["entries"][0]["seen_at"] is not None


def test_the_limit_holds_at_once_over_all_projects_and_can_be_none(world, boats):
    kites = world.enroll(KITES, "Kites")["id"]
    world.write(kites, "Which tail", "A", by="rs-dev-b")
    assert len(ids(world.press(kites))) == 1
    for number in range(3):
        world.write(boats, f"Hull {number}", f"Decision {number}")
    assert len(ids(world.press(boats))) == 2
    world.limit(2)
    assert (len(ids(world.digest(kites))), len(ids(world.press(boats)))) == (1, 1)
    world.limit(0)
    assert (ids(world.press(kites)), ids(world.press(boats))) == ([], []) and world.used() == 3
    world.limit(4)
    assert len(ids(world.digest(boats))) == 2, "what was shown comes back, and no slot is taken by looking"
    assert len(ids(world.press(boats))) == 3
    assert digest.MAP_DIGEST_DEFAULT <= digest_routes.MAP_DIGEST_MAX


# ── A day ─────────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def denver(monkeypatch):
    monkeypatch.setenv("TZ", "America/Denver")
    time.tzset()
    yield lambda *at: timegm((*at, 0))
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize(
    ("midnight", "hours"),
    [((2030, 3, 10, 7, 0), 23), ((2030, 11, 3, 6, 0), 25), ((2030, 6, 1, 6, 0), 24)],
    ids=["the clocks go forward", "the clocks go back", "an ordinary day"],
)
def test_a_day_ends_at_local_midnight_however_long_it_is(world, boats, denver, midnight, hours):
    world.limit(1)
    start = denver(*midnight)
    world.clock.now = start
    first, second, third = (world.write(boats, f"Hull {number}", f"Decision {number}") for number in range(3))
    day = world.press(boats)
    world.clock.now = start + hours * 3600 - 1
    assert world.press(boats) == day, "one second before midnight it is the same day"
    world.clock.now += 1
    assert world.digest(boats)["entries"] == [] and world.digest(boats)["day"] != day["day"]
    after = world.press(boats)
    assert len(ids(after)) == 1 and set(ids(after)) < {first, second, third} - set(ids(day))
    world.clock.now = start + 3600  # the clock was set back: that day has no slot left
    assert world.press(boats) == {**day, "rev": world.digest(boats)["rev"]}


def test_an_empty_day_stays_empty(world, boats):
    world.write(boats, "Done, and nothing to decide", changes=None)
    world.map.store.append_event(boats, read("result", result("A report alone", world.read_report(boats, "S1"))))
    world.keep(boats, test="Float ten.")
    assert world.press(boats)["entries"] == [] and world.used() == 0
    late = world.write(boats, "Which hull")
    world.clock.now += digest.WAIT_SECONDS + 1
    world.keep(boats, "Would oil help?")
    assert world.press(boats)["entries"] == [] and world.used() == 0, "no older card fills a day up"
    assert late in json.dumps(world.ask_map(search(boats, "hull")))


# ── What is worth it ──────────────────────────────────────────────────────────────────────────────────────────────


def test_a_contradicted_assumption_is_shown_first_and_a_suggestion_of_one_is_not(world, boats):
    wax, oil = world.keep(boats, "Wax floats longest"), world.keep(boats, "Oil floats longest")
    against = world.write(boats, "Wax sinks", changes=None)
    guessed = world.write(boats, "Oil sinks", changes=None)
    world.clock.now += 60
    trade = world.write(boats, "Which hull", "Which fold is sold")
    world.joins(boats, "contradicts", against, wax, reason="Ten waxed boats sank.")
    world.joins(boats, "contradicts", guessed, oil, standing="suggested", basis="shared_terms")
    reply = world.press(boats)
    assert ids(reply) == [against, trade]
    assert why(reply) == [("assumption", "Ten waxed boats sank.", wax), ("trade_off", "Which fold is sold", None)]


def test_a_changed_criterion_is_one_that_changed_after_the_card_was_written(world, boats):
    wax = world.keep(boats, test="Float ten minutes.")
    world.changes(boats, wax, test="Float an hour.")
    card = world.write(boats, "Wax holds", changes=None, evidence=[wax])
    world.changes(boats, wax, detail="I still think so.")
    world.changes(boats, wax, test="Float  an HOUR.")
    assert world.press(boats)["entries"] == []
    world.clock.now += 60
    world.changes(boats, wax, test="Float two hours.")
    reply = world.press(boats)
    assert (ids(reply), why(reply)) == ([card], [("criterion", "Float two hours.", wax)])
    world.clock.now += 60
    world.changes(boats, wax, state="declined", reason="No wax.")
    assert world.digest(boats)["entries"] == [], "an idea that was declined holds nothing to it"


def test_a_decision_that_was_replaced_is_a_changed_criterion(world, boats):
    asked = {"kind": "decision", "actor": THE_OPERATOR, "state": "answered", "detail": None}
    store = world.map.store
    old = store.append_event(boats, read("decision", {**fact("How long?"), **asked, "answer": "Ten minutes."})).item["id"]
    card = world.write(boats, "Wax holds", changes=None, evidence=[old])
    new = store.append_event(boats, read("decision", {**fact("How long now?"), **asked, "answer": "An hour."})).item["id"]
    world.joins(boats, "replaces", new, old)
    after = world.write(boats, "Oil holds", changes=None, evidence=[old])
    reply = world.press(boats)
    assert (ids(reply), why(reply)) == ([card], [("criterion", "How long now?", new)]), f"{after} knew of it"


def test_a_card_whose_source_was_withdrawn_gets_no_slot_and_loses_its_place(world, boats):
    gone = {"state": "missing", "reason": "removed"}
    shown = world.write(boats, "Which hull", "One", evidence=[world.read_report(boats, "S1")])
    assert ids(world.press(boats)) == [shown]
    world.read_report(boats, "S1", coverage=gone)
    world.write(boats, "Which sail", "Two", evidence=[world.read_report(boats, "S2", coverage=gone)])
    asked = {"kind": "decision", "actor": BRIDGE, "detail": None, "answer": None, "reason": "Not now."}
    taken = world.map.store.append_event(boats, read("decision", {**fact("How far?"), **asked, "state": "withdrawn"}))
    world.write(boats, "How far it goes", "Three", evidence=[taken.item["id"]])
    assert world.press(boats)["entries"] == [] and world.used() == 1, "and its slot stays taken"
    assert shown in json.dumps(world.ask_map(search(boats, "hull")))


def test_one_outcome_that_two_turns_report_takes_one_slot_and_new_evidence_another(world, boats):
    report = world.read_report(boats, "S1")
    first = world.write(boats, "Which hull", "Which fold is sold", evidence=[report])
    world.press(boats)
    world.clock.now += 60
    world.write(boats, "The hulls, again", "Which  Fold is SOLD", evidence=[report], outcome="In other words.")
    assert ids(world.press(boats)) == [first]
    world.read_report(boats, "S1", coverage={"state": "covered", "reason": None}, title="The report, as it was")
    assert ids(world.press(boats)) == [first] and world.used() == 1
    world.read_report(boats, "S1", "sha256:" + "b" * 64)
    reply = world.press(boats)
    assert len(ids(reply)) == 1 and world.used() == 2, "both rest on other bytes now, and they are one outcome still"


def test_a_link_that_rests_on_what_was_withdrawn_says_nothing_any_more(world, boats):
    wax = world.keep(boats, "Wax floats longest")
    card = world.write(boats, "Wax sinks", changes=None)
    world.joins(boats, "contradicts", card, wax, evidence=[world.read_report(boats, "S1")])
    assert why(world.press(boats)) == [("assumption", "Wax floats longest", wax)]
    world.read_report(boats, "S1", coverage={"state": "missing", "reason": "removed"})
    assert world.digest(boats)["entries"] == []


def test_two_cards_on_one_proven_result_rest_on_the_same_evidence(world, boats):
    report = world.read_report(boats, "S1")
    proven = world.map.store.append_event(boats, read("result", result("A report", report))).item["id"]
    first = world.write(boats, "Which hull", evidence=[proven])
    world.press(boats)
    world.write(boats, "Which hull, again", evidence=[report], outcome="In other words.")
    assert ids(world.press(boats)) == [first] and world.used() == 1


def test_the_commit_that_two_cards_name_is_the_same_evidence_and_without_one_it_is_what_they_found(world, boats):
    world.limit(10)
    for revision in (HEAD, HEAD, "b" * 40):
        world.write(boats, "Which hull", revision=revision, outcome=f"Said {world.made} times.")
    assert len(ids(world.press(boats))) == 2
    for outcome in ("It sank.", "It  SANK.", "It floats."):
        world.write(boats, "Which sail", "The sail", outcome=outcome)
    assert len(ids(world.press(boats))) == 4


def test_a_run_that_is_no_longer_the_projects_is_not_shown(world, boats):
    world.step("S1", "Fold the hulls")
    world.select(boats, world.run_ref(boats))
    step = wire.source_id(boats, {"kind": "step", "run": world.run_id, "step": "S1"})
    card = world.write(boats, "Which hull", evidence=[step])
    assert ids(world.press(boats)) == [card]
    with world.runs.db.write() as conn:
        conn.execute("UPDATE lead_runs SET repo = ? WHERE id = ?", (KITES, world.run_id))
    world.write(boats, "Which sail", "Another", evidence=[step])
    assert world.press(boats)["entries"] == [] and world.used() == 1
    world.refused("unknown_ref", {"op": "mark_seen", "project": boats, "card": card, "rev": 1}, headers=OPERATOR)


def test_the_cursors_that_a_catch_up_keeps_make_nothing_new_and_take_nothing_away(world, boats):
    """`catch_up.py` keeps them as events of kind `history`, which are in no index."""
    world.step("S1", "Fold the hulls")
    world.select(boats, world.run_ref(boats))
    step = wire.source_id(boats, {"kind": "step", "run": world.run_id, "step": "S1"})
    card = world.write(boats, "Which hull", evidence=[step])
    shown = world.press(boats)
    assert ids(shown) == [card]
    store = world.map.store

    def catches_up(said):
        """One more event of the run that is no evidence, and the operator looks at what changed."""
        world.runs.event(world.run_id, said, "S1")
        before = store.read_as_of(boats).rev
        response, text = world.rack.call("POST", "/map", {"op": "changes_since", "project": boats}, headers=OPERATOR)
        assert response.status == 200, text
        with store.db.read() as conn:
            kinds = conn.execute("SELECT kind FROM map_events WHERE project = ? AND rev > ?", (boats, before)).fetchall()
        assert [row["kind"] for row in kinds] == ["history"]

    catches_up("spawned")
    after = world.press(boats)
    assert after == {**shown, "rev": after["rev"]} and after["rev"] > shown["rev"] and world.used() == 1
    world.sees(boats, card, after["rev"])
    world.clock.now += digest.WAIT_SECONDS + 1
    since = int(world.clock.now)
    catches_up("failed")  # the first event of the week
    assert store.read_as_of(boats).results_touched(since) == []
    late = world.write(boats, "Which sail", "Another", evidence=[step])
    assert store.read_as_of(boats).results_touched(since) == [late]
    assert ids(world.press(boats)) == [late]


# ── Seen ──────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_what_was_seen_takes_no_slot_until_something_new_is_said_of_it(world, boats):
    wax = world.keep(boats, "Wax floats longest")
    card = world.write(boats, "Wax sinks")
    plain = world.write(boats, "Nothing to decide", changes=None)
    rev = world.digest(boats)["rev"]
    first = world.sees(boats, card)
    world.clock.now += 60
    assert world.sees(boats, card) == {**first, "replayed": True} and first["seen_at"] is not None
    assert world.sees(boats, plain) == {"ok": True, "card": plain, "seen_at": None, "replayed": False}
    assert world.press(boats)["entries"] == [] and world.used() == 0
    world.joins(boats, "contradicts", card, wax)
    assert world.sees(boats, card, rev)["replayed"], "opened from the view before: the link was not seen"
    (entry,) = world.press(boats)["entries"]
    assert (entry["card"]["id"], entry["why"]["kind"], entry["seen_at"]) == (card, "assumption", None)
    world.sees(boats, card)
    (entry,) = world.press(boats)["entries"]
    assert entry["seen_at"] == int(world.clock.now), "it stays where it is for the day"
    world.refused("ahead", {"op": "mark_seen", "project": boats, "card": card, "rev": 9999}, headers=OPERATOR)
    for other in (wax.replace("idea", "result"), "result-" + "0" * 12):
        world.refused("unknown_ref", {"op": "mark_seen", "project": boats, "card": other, "rev": rev}, headers=OPERATOR)


@pytest.fixture
def talk(tmp_path, monkeypatch):
    class Turns(Asks, Talk):
        pass

    built = Turns(tmp_path, monkeypatch)
    transcript.configure_transcript_roots([str(tmp_path / ".claude-a")])
    yield built
    transcript.configure_transcript_roots(())
    built.httpd.shutdown()
    built.httpd.server_close()


AFTER = {"decision": "Which fold the shop sells", "changes": "Whether wax is worth it", "unless": None}


def test_to_settle_a_card_makes_it_neither_new_nor_seen(talk):
    ref = talk.leaves(next=AFTER)
    talk.index()
    (before,) = talk.press(talk.project)["entries"]
    assert before["card"]["card"]["standing"] == "provisional" and talk.ending(ref)["standing"] == "settled"
    talk.clock.now += 60
    (after,) = talk.press(talk.project)["entries"]
    assert after["card"]["card"]["standing"] == "settled" and talk.used() == 1
    assert {**after, "card": None} == {**before, "card": None} and after["seen_at"] is None
    talk.sees(talk.project, ref)
    assert talk.ending(ref)["standing"] == "settled"


def test_the_merge_that_settles_a_card_is_no_new_evidence_for_it(talk):
    talk.works_on()
    ref = talk.leaves(next=AFTER)
    assert ids(talk.press(talk.project)) == [ref]
    talk.close("S1", MERGED)
    assert talk.ending(ref)["by"] == "merge"
    assert ids(talk.press(talk.project)) == [ref] and talk.used() == 1


@pytest.mark.parametrize("quiet", [True, False])
def test_the_digest_and_the_marks_of_a_row_do_not_touch_each_other(talk, quiet):
    """A turn that said that it is quiet, or whose answer was read, can leave a card that is worth reading, and stays what it was."""
    talk.rack.switches.save({"set": {QUIET_TURNS: True}})
    talk.turn(text="<rack-wake>the kites are folded</rack-wake>")
    ref = talk.send(next=AFTER)["card"]
    if quiet:
        response, text = talk.rack.call("POST", QUIET_ROUTE, {}, pane=PANE_OF["rs-dev-a"])
        assert response.status == 200, text
    talk.hook("Stop", **talk.prompt)
    talk.rack.call("POST", "/open-work/read", {"session": "rs-dev-a"}, headers=PAGE)

    def rows():
        sessions = json.loads(talk.rack.call("GET", "/snapshot", headers=PAGE)[1])["sessions"]
        return [{name: value for name, value in row.items() if "age" not in name} for row in sessions]

    before = rows()
    assert bool(next(row for row in before if row["session"] == "rs-dev-a").get("quiet")) is quiet
    assert ids(talk.press(talk.project)) == [ref]
    talk.sees(talk.project, ref)
    assert rows() == before


# ── Nobody else ───────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("op", ["digest", "allocate_slots", "mark_seen", "digest_limit"])
def test_no_pane_is_told_even_with_the_operators_secret_and_nothing_is_kept(world, boats, op):
    card = world.write(boats, "Which hull")
    more = {"mark_seen": {"project": boats, "card": card, "rev": 1}, "digest_limit": {"limit": 0}}
    asked = {"op": op, **more.get(op, {"project": boats})}
    for sent in ({"headers": PAGE}, {"session": "rs-dev-a"}, {"session": "rs-dev-a", "headers": OPERATOR}):
        world.refused("not_operator", asked, **sent)
    assert not any(world.table(f"map_digest_{name}") for name in ("receipts", "days", "limit"))


def test_a_switch_that_is_turned_off_half_way_takes_no_slot(world, boats, monkeypatch):
    world.write(boats, "Which hull")
    found = digest_routes.worth_reading

    def then_off(*asked):
        world.rack.switches.save({"set": {PROJECT_MAP: False}})
        return found(*asked)

    monkeypatch.setattr(digest_routes, "worth_reading", then_off)
    world.refused("off", {"op": "allocate_slots", "project": boats}, headers=OPERATOR)
    assert world.table("map_digest_receipts") == world.table("map_digest_days") == []


@pytest.mark.parametrize("session", ["rs-dev-a", "rs-dev-c", None], ids=["worker", "lead", "a page with no secret"])
def test_no_reply_of_anybody_else_changes_with_a_slot_or_a_look(tmp_path, monkeypatch, session):
    class Both(Seen, Rack):
        pass

    rack = Both(tmp_path, monkeypatch)
    try:
        boats = rack.enroll()["id"]
        card = Rack.write(rack, boats, "Which hull")
        rack.everything_for(boats, session)
        before = rack.everything_for(boats, session)
        assert ids(rack.press(boats)) == [card]
        rack.sees(boats, card)
        rack.limit(1)
        assert rack.everything_for(boats, session) == before
    finally:
        rack.httpd.shutdown()
        rack.httpd.server_close()
