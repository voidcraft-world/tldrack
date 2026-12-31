"""Ideas that are pinned, proposed and decided (`tldrack/project_map/ideas.py`, `idea_routes.py`), over real HTTP on runs that a real
rack keeps. Whatever happens to where an idea was found, there is one of it, in the words it was kept in."""

import hashlib
import json
import threading

import pytest
from lead_fakes import H2
from test_map_routes import BOATS, KITES, OPERATOR, PAGE, SECRET_HEADER, World, search
from test_map_run_sources import MERGED, PLAN, plan_with
from test_map_store import BRIDGE, SCOPE, edge, idea, read, result, source
from test_map_store import OPERATOR as THE_OPERATOR
from test_memory_routes import LINEAGES, PANES

from tldrack.project_map import reads, store, wire
from tldrack.project_map.ideas import decide_idea, pin_idea
from tldrack.project_map.store import MapEvent, MapRefused, MapStore
from tldrack.project_map.wire import question_standing
from tldrack.rack_db import RackDb

CONVERSATION = "33333333-3333-4333-8333-333333333333"
WORDS = {
    "detail": "Wax  keeps the damp out.\n\nI think.",
    "test": "Wax ten, float ten.",
    "owner": "me",
    "revisit": "When it rains.",
}
WHY = {"park": "No wax left.", "decline": "It smells.", "settle": "Ten floated."}


class Ideas(World):
    def keep(self, project, title="Would wax help?", *, op="pin", press="press-0001", origin=None, **more):
        blank = {"detail": None, "test": None, "owner": None, "scope": None, "revisit": None, "evidence": []}
        return {"op": op, "press": press, "project": project, "title": title, "origin": origin, **blank, **more}

    def pin(self, project, *args, **more):
        return self.operate(self.keep(project, *args, **more))

    def propose(self, project, *args, session="rs-dev-a", **more):
        return self.ask_map(self.keep(project, *args, op="propose", **more), session=session)

    def decision(self, kept, decision, press="press-0100", **more):
        blank = {"reason": WHY.get(decision), "scope": SCOPE if decision == "settle" else None, "revisit": None, "evidence": []}
        named = {"project": kept["project"], "idea": kept["id"], "if_rev": kept["rev"]}
        return {"op": "decide", "press": press, "decision": decision, **named, **blank, **more}

    def decide(self, kept, decision, press="press-0100", **more):
        return self.operate(self.decision(kept, decision, press, **more))["idea"]

    def history(self, kept):
        return self.ask_map({"op": "history", "project": kept["project"], "record": kept["id"]})["records"]

    def ideas(self, project):
        return [each for each in self.select(project, None)["records"] if each["kind"] == "idea"]

    def ref(self, project, kind, **named):
        return wire.source_id(project, {"kind": kind, **({} if kind == "decision" else {"run": self.run_id}), **named})

    def shown(self, project, kept, ref):
        """The source `ref` as somebody who opens the idea sees it."""
        return next(each for each in self.select(project, kept["id"])["sources"] if each["id"] == ref)

    def restart(self):
        """The same rack.sqlite as another process finds it, with its index made again."""
        again = MapStore(RackDb(self.tmp_path / "rack.sqlite"), lambda: self.rows, clock=self.clock)
        for project in again.projects():
            again.rebuild_index(project.id)
        return again


@pytest.fixture
def world(tmp_path, monkeypatch):
    built = Ideas(tmp_path, monkeypatch)
    yield built
    built.httpd.shutdown()
    built.httpd.server_close()


@pytest.fixture
def boats(world):
    return world.enroll()["id"]


# ── One pin ───────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_pin_keeps_the_operators_words_and_where_it_was_found_though_nobody_opened_that_run(world, boats):
    world.fill()
    origin = world.ref(boats, "report", step="S1")
    kept = world.pin(boats, origin=origin, scope=SCOPE, **WORDS)
    said = kept["idea"]
    assert not kept["replayed"] and (said["state"], said["actor"], said["origin"]) == ("open", THE_OPERATOR, origin)
    assert {name: said[name] for name in WORDS} == WORDS and said["scope"] == SCOPE
    assert world.shown(boats, said, origin)["locator"] == {"kind": "report", "run": world.run_id, "step": "S1"}
    assert said["id"] in {each["id"] for each in world.select(boats, world.run_ref(boats))["records"]}
    assert [each["id"] for each in world.ask_map(search(boats, "wax damp"))["records"]] == [said["id"]]


@pytest.mark.parametrize("kind", ["run", "step", "report", "merge", "decision", "plan_step", "turn"])
def test_an_idea_is_pinned_from_any_source_of_the_project(world, boats, kind):
    world.fill()
    named = {"report": {"step": "S1"}, "step": {"step": "S1"}, "merge": {"step": "S2"}}.get(kind, {})
    if kind == "decision":
        named = {"decision": world.ask("Or this way?")}
    ref = world.ref(boats, kind, **named) if kind not in ("plan_step", "turn") else None
    if kind == "plan_step":  # of no one run, so it is there once a run that it was for was opened
        ref = next(s["id"] for s in world.select(boats, world.run_ref(boats))["sources"] if s["locator"]["kind"] == kind)
    if kind == "turn":
        turn = source(boats, {"kind": "turn", "conversation": CONVERSATION, "turn": "turn-7"}, title="A turn")
        ref = world.map.store.append_event(boats, read("source", turn)).item["id"]
    said = world.pin(boats, origin=ref)["idea"]
    assert world.shown(boats, said, ref)["locator"]["kind"] == kind


def test_the_same_press_keeps_one_idea_however_often_and_wherever_it_is_sent(world, boats):
    world.fill()
    asked = world.keep(boats, origin=world.run_ref(boats), **WORDS)
    replies = []
    threads = [threading.Thread(target=lambda: replies.append(world.operate(asked))) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(each["replayed"] for each in replies) == [False] + [True] * 5
    assert len({json.dumps(each["idea"], sort_keys=True) for each in replies}) == 1
    said = replies[0]["idea"]
    world.decide(said, "park")
    assert world.operate(asked) == {"ok": True, "idea": said, "replayed": True}, "what that press made, and not what is now"
    again = pin_idea(world.restart(), boats, asked)
    assert (again.replayed, again.item) == (True, said)
    assert len(world.ideas(boats)) == 1
    world.refused("press_conflict", {**asked, "title": "Would oil help?"}, headers=OPERATOR)
    world.refused("press_conflict", world.decision(said, "park", asked["press"]), headers=OPERATOR)


def test_two_presses_at_one_revision_leave_one_decision(world, boats):
    said = world.pin(boats)["idea"]
    second = world.restart()
    got, start = [], threading.Barrier(2)

    def press(held, decision, name):
        start.wait()
        try:
            got.append(decide_idea(held, boats, world.decision(said, decision, name)).item)
        except MapRefused as refused:
            got.append(refused)

    pair = [(world.map.store, "park", "press-0101"), (second, "decline", "press-0102")]
    threads = [threading.Thread(target=press, args=each) for each in pair]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    (lost,) = [each for each in got if isinstance(each, MapRefused)]
    (won,) = [each for each in got if not isinstance(each, MapRefused)]
    assert lost.code == "stale_rev" and lost.current == won
    assert [each["state"] for each in world.history(said)] == [won["state"], "open"]
    stale = world.refused("stale_rev", world.decision(said, "settle", "press-0103"), headers=OPERATOR)
    assert stale["current"] == won


# ── Each decision ─────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_history_says_who_changed_it_and_why(world, boats):
    world.report("S1")
    origin = world.ref(boats, "report", step="S1")
    draft = world.propose(boats, origin=origin, evidence=[origin], **WORDS)["idea"]
    now, presses = draft, iter(range(200, 300))
    for decision, more in (
        ("accept", {}),
        ("park", {"revisit": "When there is wax."}),
        ("reopen", {}),
        ("settle", {"evidence": [wire.source_id(boats, {"kind": "step", "run": world.run_id, "step": "S1"})]}),
        ("reopen", {"reason": "It sank after all."}),
        ("decline", {}),
        ("reopen", {}),
    ):
        world.clock.now += 60
        now = world.decide(now, decision, f"press-0{next(presses)}", **more)
    told = list(reversed(world.history(draft)))
    assert [each["state"] for each in told] == ["proposed", "open", "parked", "open", "settled", "open", "declined", "open"]
    reasons = [None, None, WHY["park"], None, WHY["settle"], "It sank after all.", WHY["decline"], None]
    assert [each["reason"] for each in told] == reasons
    assert [each["actor"]["kind"] for each in told] == ["session"] + ["operator"] * 7
    assert told[0]["actor"]["lineage"] == LINEAGES["rs-dev-a"]
    assert [each["observed_at"] - told[0]["observed_at"] for each in told] == [60 * n for n in range(8)]
    waits = [WORDS["revisit"]] * 2 + ["When there is wax."] * 2 + [None] * 4
    assert [each["revisit"] for each in told] == waits, "an idea that opens keeps what it waits for"
    assert [each["scope"] for each in told] == [None] * 4 + [SCOPE] * 4
    assert [each["evidence"] == [origin] for each in told] == [True] * 4 + [False] * 4
    for name in ("title", "origin", "detail", "test", "owner"):
        assert {each[name] for each in told} == {draft[name]}
    again = world.restart().read_as_of(boats)
    assert again.history(draft["id"])[0] == world.history(draft)


def test_a_decision_that_does_not_apply_changes_nothing(world, boats):
    now, before = world.pin(boats)["idea"], 0
    for state in ("open", "parked", "declined", "settled"):
        if state != "open":
            step = {"parked": "park", "declined": "decline", "settled": "settle"}[state]
            now = world.decide(world.pin(boats, press=f"press-{state}")["idea"], step, f"press-to-{state}")
        before = world.events()
        for decision, changes in wire.MAP_IDEA_CHANGES.items():
            if state not in changes:
                reply = world.refused("bad_transition", world.decision(now, decision, "press-0300"), headers=OPERATOR)
                assert state in reply["error"] and now["title"] not in reply["error"]
        assert world.events() == before
    draft = world.propose(boats)["idea"]
    for decision in ("settle", "reopen"):
        world.refused("bad_transition", world.decision(draft, decision, "press-0301"), headers=OPERATOR)


# ── Only `settle` settles ─────────────────────────────────────────────────────────────────────────────────────────


def test_no_session_and_no_page_without_the_secret_decides(world, boats):
    said = world.pin(boats)["idea"]
    draft = world.propose(boats)["idea"]
    before = world.events()
    for kept, decision in ((said, "settle"), (said, "park"), (draft, "accept"), (draft, "decline")):
        asked = world.decision(kept, decision)
        world.refused("not_operator", asked, session="rs-dev-a")
        for headers in (PAGE, {SECRET_HEADER: "s" * 43}, {**PAGE, SECRET_HEADER: "wrong"}):
            world.refused("not_operator", asked, headers=headers)
    world.refused("not_operator", world.keep(boats), session="rs-dev-a")
    world.refused("no_session", world.keep(boats, op="propose"), headers=OPERATOR)
    world.refused("invalid", {**world.keep(boats, op="propose"), "state": "settled"}, session="rs-dev-a")
    assert world.events() == before


def test_the_store_takes_no_settled_idea_from_a_session_or_from_the_bridge(world, boats):
    said = world.pin(boats)["idea"]
    draft = world.propose(boats)["idea"]
    actor = draft["actor"]
    done = {"state": "settled", "reason": "Merged.", "scope": SCOPE}
    for producer in (actor, BRIDGE):
        for kept in (said, draft):
            for speaks in (producer, THE_OPERATOR):
                event = MapEvent(
                    "idea",
                    {**idea(**done), "actor": speaks},
                    producer,
                    subject=kept["id"],
                    if_rev=kept["rev"],
                    press="press-0400",
                )
                with pytest.raises((MapRefused, wire.MapInvalid)):
                    world.map.store.append_event(boats, event)
    assert {each["state"] for each in world.ideas(boats)} == {"open", "proposed"}


def test_a_link_and_a_merge_are_reasons_to_ask_and_settle_nothing(world, boats):
    world.step("S1", "Wax the boats")
    said = world.pin(boats, origin=world.ref(boats, "step", step="S1"))["idea"]
    world.close("S1", MERGED)
    merged = next(r for r in world.select(boats, world.run_ref(boats))["records"] if r["kind"] == "result")
    assert merged["proof"]["kind"] == "merge"
    keep = world.map.store.append_event
    guess = edge("settles", merged["id"], said["id"], standing="suggested", basis="shared_terms")
    guessed = keep(boats, read("edge", guess))
    page = world.select(boats, said["id"])
    assert [each["standing"] for each in page["edges"] if each["relation"] == "settles"] == ["suggested"]
    # Even a proof with a scope and a reason, whose link the operator confirms, leaves the idea for the operator to settle.
    cited = {"scope": SCOPE, "reason": "Ten floated."}
    proven = result("Waxed boats float", merged["evidence"][0], **cited)
    proof = keep(boats, read("result", proven)).item
    sure = {**guess, "from_id": proof["id"], "standing": "confirmed", "basis": "operator", "actor": THE_OPERATOR}
    keep(boats, MapEvent("edge", sure, THE_OPERATOR, press="press-edge", asked="yes"))
    assert guessed.item["standing"] == "suggested"
    page = world.select(boats, said["id"])
    (now,) = [each for each in page["records"] if each["kind"] == "idea"]
    assert now == said and question_standing(now, page) in ("open", "unknown")
    settled = world.decide(said, "settle", evidence=[proof["id"]])
    assert (settled["state"], settled["evidence"]) == ("settled", [proof["id"]])


# ── Where it was found goes, and the idea stays ───────────────────────────────────────────────────────────────────


def test_an_idea_outlives_its_report_and_says_that_the_proof_is_gone(world, boats):
    path = world.report("S1")
    origin = world.ref(boats, "report", step="S1")
    said = world.pin(boats, origin=origin, **WORDS)["idea"]
    assert world.shown(boats, said, origin)["coverage"]["state"] == "covered"
    path.write_text("Written anew.", encoding="utf-8")
    moved = world.shown(boats, said, origin)
    assert moved["revision"] != moved["latest"] == f"sha256:{hashlib.sha256(b'Written anew.').hexdigest()}"
    path.unlink()
    gone = world.shown(boats, said, origin)
    assert gone["coverage"] == {"state": "missing", "reason": "removed"} and gone["locator"]["step"] == "S1"
    path.mkdir()
    assert world.shown(boats, said, origin)["coverage"] == {"state": "unavailable", "reason": "unreadable"}
    assert world.ideas(boats) == [said]
    world.decide(said, "park")  # a source that is gone keeps nobody from deciding


def test_a_merge_at_another_head_a_handoff_and_a_new_plan_leave_the_idea_as_it_is(world, boats):
    world.fill()
    merge = world.ref(boats, "merge", step="S2")
    said = world.pin(boats, origin=merge, **WORDS)["idea"]
    first = world.shown(boats, said, merge)
    world.runs.update_step(world.run_id, "S2", merged={"at": world.clock.now, **MERGED, "head": H2})
    world.runs.update_step(world.run_id, "S2", worker_session="wt-other", worker_lineage=CONVERSATION)
    world.plans.put(PLAN, plan_with("2.1"))
    world.clock.now += 60
    now = world.shown(boats, said, merge)
    assert (first["revision"], now["revision"]) == (MERGED["head"], H2)
    assert (
        world.ideas(boats)
        == [said]
        == [each for each in world.restart().read_as_of(boats).records()[0] if each["kind"] == "idea"]
    )


def test_a_session_that_moved_to_another_pane_and_name_proposes_once(world, boats, monkeypatch):
    monkeypatch.setitem(PANES, "%9", "boats-9")  # there from the start: the bridge does not look for a new pane at once
    world.report("S1")
    asked = {"origin": world.ref(boats, "report", step="S1"), "press": "press-0500"}
    first = world.propose(boats, **asked)
    world.live["boats-9"] = {**world.live.pop("rs-dev-a"), "pane_id": "%9"}
    again = world.ask_map(world.keep(boats, op="propose", **asked), headers={"X-VC-Pane": "%9"})
    assert again == {**first, "replayed": True}
    assert len(world.ideas(boats)) == 1


# ── Whose words they are ──────────────────────────────────────────────────────────────────────────────────────────


def kept_words(world):
    with world.map.store.db.read() as conn:
        bodies = [row[0] for row in conn.execute("SELECT body FROM map_events")]
        return "\n".join([*bodies, *(row[0] for row in conn.execute("SELECT quotes FROM map_quotes"))])


def test_a_purge_takes_a_drafts_words_at_every_version_and_none_of_the_operators(world, boats):
    world.report("S1", "The walrus ledger says no.")
    world.ask("Which way?")
    origin, other = world.ref(boats, "report", step="S1"), world.run_ref(boats)
    mine = world.pin(boats, "Is the walrus right?", origin=origin, detail="A walrus told me.", revisit="Ask the walrus.")["idea"]
    quoted = {"detail": "walrus-draft says no.", "test": "Ask walrus-draft again.", "owner": "walrus-draft"}
    quoted["scope"] = {"paths": ["src/walrus-draft.py"], "revision": None, "conditions": "As walrus-draft says."}
    draft = world.propose(boats, "Ask again?", origin=origin, **quoted)["idea"]
    parked = world.decide(world.decide(draft, "accept", "press-0601"), "park", "press-0602", revisit="In my own time.")
    settled = world.decide(parked, "settle", "press-0603", evidence=[other])
    # One that rests on the report only by way of another record, and one that has nothing to do with it.
    world.propose(boats, "By way of it?", press="press-0604", evidence=[draft["id"]], detail="walrus-draft, they say.")
    apart = world.propose(boats, "Apart?", press="press-0605", origin=other, detail="Something else.")["idea"]
    assert settled["detail"] == quoted["detail"]
    world.map.store.purge_quotes(boats, origin)
    assert "walrus-draft" not in kept_words(world)
    by_id = {each["id"]: each for each in world.ideas(boats)}
    assert by_id[mine["id"]] == mine and by_id[apart["id"]] == apart
    now = by_id[draft["id"]]
    assert (now["title"], now["detail"], now["test"], now["owner"]) == ("Ask again?", None, None, None)
    assert (now["state"], now["reason"], now["origin"]) == ("settled", WHY["settle"], origin)
    assert [each["revisit"] for each in world.history(draft)] == [None, "In my own time.", None, None]
    reopened = world.decide(now, "reopen", "press-0606")
    assert reopened["detail"] is None, "what was purged does not come back"
    world.map.store.purge_quotes(boats)
    assert {each["id"]: each for each in world.ideas(boats)}[mine["id"]] == mine


def test_a_drafts_scope_is_purged_until_the_operator_settles_with_it(world, boats):
    world.report("S1")
    origin = world.ref(boats, "report", step="S1")
    first, second = (world.propose(boats, press=f"press-065{n}", origin=origin, scope=SCOPE)["idea"] for n in range(2))
    first = world.decide(first, "accept", "press-0660")
    settled = world.decide(world.decide(second, "accept", "press-0661"), "settle", "press-0662", scope=SCOPE)
    world.map.store.purge_quotes(boats, origin)
    by_id = {each["id"]: each for each in world.ideas(boats)}
    assert by_id[first["id"]] == {**first, "scope": None}
    assert by_id[settled["id"]] == settled, "the same scope, and the operator said it"
    assert [each["scope"] for each in world.history(settled)] == [SCOPE, None, None]
    world.map.store.purge_quotes(boats)
    assert world.decide(settled, "reopen", "press-0663")["scope"] == SCOPE


def test_a_secret_in_a_draft_is_taken_out_and_the_operators_words_are_left_alone(world, boats):
    token = "ghp_" + "a1B2" * 9
    said = {"detail": f"It printed {token}.", "test": f"Use {token}", "scope": {**SCOPE, "conditions": f"With {token}"}}
    asked = {"title": f"Is {token} right?", "owner": token, "revisit": f"When {token} ends", **said}
    draft = world.propose(boats, press="press-0701", **asked)["idea"]
    assert token not in json.dumps(draft) and token not in kept_words(world)
    assert world.propose(boats, press="press-0701", **asked) == {"ok": True, "idea": draft, "replayed": True}
    named = {"scope": {**SCOPE, "paths": ["src/fold.py", f"out/{token}.txt"]}}
    before = world.events()
    refused = world.refused("invalid", world.keep(boats, op="propose", press="press-0703", **named), session="rs-dev-a")
    assert token not in json.dumps(refused) and world.events() == before
    assert world.pin(boats, press="press-0702", **asked)["idea"]["detail"] == said["detail"]


# ── One project ───────────────────────────────────────────────────────────────────────────────────────────────────


def test_an_idea_names_only_what_its_own_project_has(world, boats):
    kites = world.enroll(KITES, "Kite shop")["id"]
    world.report("S1")
    world.run_id = world.start("Kites", repo=KITES)
    world.report("S1")
    theirs = world.ref(kites, "report", step="S1")
    said = world.pin(boats)["idea"]
    their_idea = world.pin(kites)["idea"]
    before = world.events()
    for ref in (theirs, "src-" + "0" * 16, world.ref(boats, "report", step="S1")):
        world.refused("unknown_ref", world.keep(boats, origin=ref, press="press-0800"), headers=OPERATOR)
        world.refused("unknown_ref", world.keep(boats, evidence=[ref], press="press-0800"), headers=OPERATOR)
        world.refused("unknown_ref", world.decision(said, "park", evidence=[ref]), headers=OPERATOR)
    world.refused("unknown_ref", {**world.decision(their_idea, "park"), "project": boats}, headers=OPERATOR)
    other = world.refused("unknown_project", world.keep(kites, op="propose"), session="rs-dev-a")
    assert other == world.refused("unknown_project", world.keep("prj-" + "0" * 12, op="propose"), session="rs-dev-a")
    assert world.events() == before
    with world.map.store.db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM finding_entries").fetchone()[0] == 0


def test_a_switch_that_goes_off_while_the_origin_is_read_keeps_no_idea(world, boats, monkeypatch):
    world.report("S1")
    opens = reads.run_records

    def read_and_off(*args, **named):
        found = opens(*args, **named)
        world.map.store.change_project(boats, if_rev=1, enabled=False)
        return found

    monkeypatch.setattr(reads, "run_records", read_and_off)
    world.refused("off", world.keep(boats, origin=world.ref(boats, "report", step="S1")), headers=OPERATOR)
    assert world.events() == 0


def test_a_full_project_says_so_of_an_origin_it_has_no_room_for_and_still_takes_the_operators_idea(world, boats, monkeypatch):
    world.report("S1")
    world.select(boats, world.run_ref(boats))
    world.report("S2")
    monkeypatch.setattr(store, "MAP_EVENTS_MAX", world.events() + store.MAP_OPERATOR_EVENTS)
    world.refused("full", world.keep(boats, origin=world.ref(boats, "report", step="S2")), headers=OPERATOR)
    world.refused("full", world.keep(boats, op="propose"), session="rs-dev-a")
    assert world.pin(boats, origin=world.ref(boats, "report", step="S1"))["idea"]["state"] == "open"


def test_a_project_that_lost_its_repository_takes_no_idea_and_keeps_those_it_has(world, boats):
    said = world.pin(boats)["idea"]
    served, world.rows = world.rows, [row for row in world.rows if row["key"] != BOATS]
    world.refused("unplaced", world.keep(boats, press="press-0900"), headers=OPERATOR)
    world.rows = served
    assert world.ideas(boats) == [said]


def test_edit_changes_only_named_fields_and_does_not_decide_or_restore_purged_words(world, boats):
    draft = world.propose(boats, **WORDS)["idea"]
    edit = {
        "op": "edit",
        "project": boats,
        "idea": draft["id"],
        "if_rev": draft["rev"],
        "press": "press-edit",
        "changes": {"title": "Wax or varnish?", "owner": None, "test": "Try both."},
    }
    world.refused("not_operator", edit, headers=PAGE)
    world.refused("invalid", {**edit, "changes": {"origin": None}}, headers=OPERATOR)
    kept = world.operate(edit)["idea"]
    assert (kept["state"], kept["title"], kept["owner"], kept["actor"]) == ("proposed", "Wax or varnish?", None, THE_OPERATOR)
    assert world.operate(edit) == {"replayed": True, "idea": kept, "ok": True}
    assert world.refused("stale_rev", {**edit, "press": "press-stale"}, headers=OPERATOR)["current"] == kept
    parked = world.decide(kept, "park", revisit="Next week.")
    world.map.store.purge_quotes(boats)
    after = world.operate({**edit, "press": "press-again", "if_rev": parked["rev"], "changes": {"owner": "Team"}})["idea"]
    assert (after["state"], after["reason"], after["revisit"]) == ("parked", WHY["park"], "Next week.")
    assert (after["detail"], after["test"], after["owner"]) == (None, "Try both.", "Team")
    assert [row["rev"] for row in world.history(draft)] == [after["rev"], parked["rev"], kept["rev"], draft["rev"]]
