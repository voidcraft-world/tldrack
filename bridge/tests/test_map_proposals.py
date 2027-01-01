"""One follow-up of a goal as a text to hand on (`project_map/proposals.py`, `proposal_routes.py`).

The project is the one of `test_map_next_goal.py`, with a plan. A session suggests a push notice, twice, and its own trace is what it cites. The
exchange that the browser reads too is what that comes to. The last part runs on a real rack over HTTP, with saved reports, a lesson and the
tables that a start of anything would write to. Every name is invented."""

import copy
import json
from pathlib import Path

import pytest

from test_map_goals import PLAN, sent
from test_map_next_goal import _no_runs, desk as _desk  # noqa: F401  (fixtures)
from test_map_own_words import lesson_of
from test_memory_routes import PANE_OF
from test_map_revisit import Rack as Revisits
from test_map_routes import BOATS, OPERATOR, PAGE
from test_map_run_sources import plan_with
from test_map_store import OPERATOR as THE_OPERATOR, OTHER, SESSION, idea

from tldrack.project_map import near, proposal_routes, wire
from tldrack.project_map.access import Caller
from tldrack.project_map.run_sources import REMOVED
from tldrack.project_map.store import MapEvent

FIXTURE_PATH = Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/map-proposals.json"
PUSH, TEST = "Would a push notice confirm it sooner?", "Push ten endings to a phone"
OURS = "Try a push notice on one phone. Stop when ten endings in a row came within a second."
STEP = {"plan": PLAN, "step": "1.1"}


def fixture():
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def check_reply(op, status, reply):
    return proposal_routes.OPS[op].check(reply) if status == 200 else proposal_routes.check_proposals_error(reply)


class Bench:
    """What the operator asks about one goal, of a desk."""

    def __init__(self, desk):
        self.desk, self.of = desk, {"project": desk.boats, "goal": desk.goal["id"]}

    def ask(self, asked, *, status=200, caller=None):
        caller = caller or Caller(not_operator=None, page=True)
        answered, reply = self.desk.asks.answer(asked, lambda: caller)
        assert answered == status, reply
        check_reply(asked["op"], status, copy.deepcopy(reply))
        return json.loads(json.dumps(reply))

    def suggests(self, title=PUSH, by=SESSION, *evidence, **more):
        said = idea(title, actor=by, evidence=list(evidence), test=TEST, state="proposed", **more)
        press = self.desk.named()
        return self.desk.kept.append_event(self.desk.boats, MapEvent("idea", said, by, press=press, asked=title)).item["id"]

    def accepts(self, ref):
        return self.desk.decide(ref, state="open", actor=THE_OPERATOR)

    def question(self, n=0, **more):
        said = self.desk.act("next_questions", goal=self.of["goal"], **more)["questions"][n]
        return {"id": said["id"], "kind": said["kind"], "ref": said["at_stake"]["ref"]}

    def asked(self, op, question=None, target=None, **more):
        return {"op": op, **self.of, "question": question or self.question(), "target": target, **more}

    def preview(self, question=None, target=None, *, status=200, **more):
        return self.ask(self.asked("preview_followup", question, target, **more), status=status)

    def approve(self, seen, *, press=None, status=200, **more):
        target = {name: seen["target"][name] for name in ("plan", "step")} if seen["target"] else None
        said = {"key": seen["key"], "text": seen["text"]["now"], "press": press or self.desk.named(), **more}
        return self.ask(self.asked("approve_text", seen["question"], target, **said), status=status)

    def decline(self, seen, version, *, press=None, status=200):
        target = {name: seen["target"][name] for name in ("plan", "step")} if seen["target"] else None
        said = {"press": press or self.desk.named(), "if_version": version}
        return self.ask(self.asked("decline_text", seen["question"], target, **said), status=status)

    def kept(self):
        return self.ask({"op": "proposals", "project": self.of["project"]})["proposals"]

    def days(self):
        with self.desk.kept.db.read() as conn:
            return [tuple(row) for row in conn.execute("SELECT * FROM map_digest_days")]

    def holds(self):
        (one,) = self.kept()
        return one["broken"]


@pytest.fixture
def desk(_desk, monkeypatch):  # noqa: F811
    """The desk, where each report is as it was saved, with one open question of a session that cites its own trace."""
    monkeypatch.setattr(near, "_steps", lambda _call: {})
    monkeypatch.setattr(near, "_report_held", lambda *_: True)
    step = {"title": "Show the receipt", "state": "todo", "notes": "Keep the sound off.", "change": "Show it."}
    steps = [{**step, "id": "1.1"}, {**step, "id": "1.2", "title": "Ship it", "state": "done"}]
    _desk.plans.held[PLAN]["plan"] = {"title": "Confirm endings", "steps": steps}
    _desk.goal = _desk.revise(_desk.goal, plans=[{"plan": PLAN, "step": None}])
    _desk.late = _desk.trace("S2", "Late on the phone", actor=SESSION)
    _desk.against(1, _desk.late)
    _desk.tick()
    return _desk


@pytest.fixture
def bench(desk):
    made = Bench(desk)
    desk.pushed = made.accepts(made.suggests(PUSH, SESSION, desk.late))
    return made


def sides(seen):
    return [(each["ref"], each["side"]) for each in seen["evidence"]]


# ── The exchange ──────────────────────────────────────────────────────────────────────────────────────────────────


def exchange_of(bench):
    """Every step of the fixture, as a store answers it now."""
    desk, steps = bench.desk, []

    def step(note, asked, status=200):
        reply = bench.ask(asked, status=status)
        steps.append({"note": note, "request": asked, "status": status, "reply": reply})
        return reply

    bench.suggests(PUSH, SESSION, desk.late)
    bench.suggests(PUSH, OTHER)
    desk.read(1, desk.trace("S3", "On time on another phone", actor=OTHER, outcome="All ten came at once."), "supports")
    desk.tick()
    asked, no_plan = bench.question(), {"op": "proposals", "project": desk.boats}
    step("Nothing was approved yet", no_plan)
    step("For a plan that is not there yet", bench.asked("preview_followup", asked))
    step("Text that would name the map", bench.asked("preview_followup", asked, text=f"Read {desk.late} first"))
    seen = step("The operator's text, for a step of a plan", bench.asked("preview_followup", asked, STEP, text=OURS))
    step("No such step", bench.asked("preview_followup", asked, {**STEP, "step": "1.2"}), 422)
    step("A question that the goal does not ask", bench.asked("preview_followup", {**asked, "id": desk.chosen}), 422)
    press = bench.asked("approve_text", asked, STEP, key=seen["key"], text=OURS, press="press-0301")
    step("Another text than the one that was reviewed", {**press, "text": OURS + " Now."}, 409)
    step("It is approved", press)
    step("The same press again", press)
    step("It holds", no_plan)
    step("The preview knows of it", bench.asked("preview_followup", asked, STEP, text=OURS))
    desk.plans.held[PLAN]["plan"]["steps"][0]["state"] = "in progress"
    desk.change(desk.late, coverage=REMOVED)
    step("The step moved on, and a source is gone", no_plan)
    gone = bench.asked("decline_text", asked, STEP, if_version=0, press="press-0302")
    step("It is taken back by a page that did not know of it", gone, 409)
    step("It is taken back", {**gone, "if_version": 1, "press": "press-0303"})
    step("A preview is declined, and never was approved", bench.asked("decline_text", asked, if_version=0, press="press-0304"))
    step("Both are declined", no_plan)
    return steps


def test_the_exchange_is_what_a_store_answers(bench):
    assert exchange_of(bench) == fixture()["exchange"]


def test_reads_the_exchange():
    for step in fixture()["exchange"]:
        assert proposal_routes.check_proposal_request(copy.deepcopy(step["request"])) == step["request"]
        assert check_reply(step["request"]["op"], step["status"], copy.deepcopy(step["reply"])) == step["reply"], step["note"]
        assert step["status"] == (200 if "code" not in step["reply"] else wire.MAP_REFUSALS[step["reply"]["code"]])


def checked(case):
    step = next(each for each in fixture()["exchange"] if each["note"] == case["step"])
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
        return proposal_routes.check_proposal_request(root["it"])
    return check_reply(step["request"]["op"], step["status"], root["it"])


def test_refuses_where_the_browser_does():
    for each in fixture()["refused"]:
        with pytest.raises(wire.MapInvalid) as refused:
            checked(each)
        assert refused.value.at == each["refused_at"], each["why"]


# ── What a suggestion is worth ────────────────────────────────────────────────────────────────────────────────────


def test_a_session_that_says_it_again_adds_nothing(desk, bench):
    first = bench.preview()
    for _ in range(3):
        bench.suggests(PUSH, SESSION, desk.late)
    again = bench.preview()
    assert (first["independent"], again["independent"]) == (0, 0)
    assert sides(again) == sides(first)
    assert [each["same"] for each in again["also"]] == [True] * 3
    assert again["evidence"][0]["same"] and again["key"] == first["key"]


def test_accepting_a_draft_does_not_make_its_author_somebody_else(desk, bench):
    asker = next(each for each in bench.preview()["evidence"] if each["side"] == "asks" and each["ref"] == desk.pushed)
    assert desk.record(desk.pushed)["actor"] == THE_OPERATOR
    assert (asker["maker"], asker["same"]) == ("boats-1", True)
    assert bench.preview()["independent"] == 0


def test_work_of_another_session_counts_once_it_was_read_against_the_case(desk, bench):
    other = desk.trace("S3", "On time on another phone", actor=OTHER)
    more = desk.trace("S4", "On time on a third phone", actor=OTHER)
    unrelated = bench.preview()
    assert unrelated["independent"] == 0 and other not in dict(sides(unrelated))
    for ref in (other, more):
        desk.read(1, ref, "supports")
    both = bench.preview()
    assert both["independent"] == 1  # two reports of one session
    assert sides(both)[:3] == [(desk.late, "against"), (more, "for"), (other, "for")]
    assert both["key"] != unrelated["key"]


def test_work_with_no_known_author_is_not_counted(desk, bench):
    desk.read(1, desk.trace("S3", "On time, who knows by whom"), "supports")
    assert bench.preview()["independent"] == 0


# ── What travels ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_draft_has_words_that_a_worker_may_see_and_places_that_a_person_can_open(bench):
    seen = bench.preview()
    lines = seen["text"]["draft"].splitlines()
    assert lines[0] == f"Question: {PUSH}"
    assert lines[1] == f"Check: {TEST}"
    assert lines[-1].startswith("Sources: report of step S2, run R")
    assert "result-" not in seen["text"]["draft"] and "One took 6 seconds." not in seen["text"]["draft"]
    assert seen["text"]["blocked"] is None and seen["key"]


def test_what_no_worker_may_see_stays_and_the_operator_may_write_their_own(desk, bench, monkeypatch):
    monkeypatch.setattr(near, "_report_held", lambda *_: False)
    seen = bench.preview()
    assert seen["parts"]["question"] == {"text": PUSH, "blocked": "access"}
    assert seen["text"]["draft"] is None and seen["key"] is None
    assert not any(each["travels"] or each["place"] for each in seen["evidence"])
    quoted = bench.preview(text=f"Please look: {PUSH}")
    assert quoted["text"]["blocked"] == "private" and quoted["key"] is None
    assert bench.preview(text=OURS)["key"]


def test_what_the_operator_wrote_is_the_operators_to_quote(desk, bench, monkeypatch):
    monkeypatch.setattr(near, "_report_held", lambda *_: False)
    desk.decide(desk.pushed, state="parked", reason="Not this one")
    mine = idea("Would a louder bell on the desk be enough?", evidence=[desk.late], test=TEST)
    desk.kept.append_event(desk.boats, MapEvent("idea", mine, THE_OPERATOR, press=desk.named(), asked="bell"))
    seen = bench.preview(text="Would a louder bell on the desk be enough?")
    assert seen["text"]["blocked"] is None and seen["key"]


def test_a_decision_is_the_operators_only_in_its_answer(desk, bench):
    """The lead asked it, so its title and its detail are the lead's words, and nobody below sees this one."""
    asked = "Should every ending wait for the slow bell first?"
    chosen = desk.decides(
        asked, desk.tick(), detail="The slow bell rings once the whole hall is quiet.", answer="No, never wait for the bell"
    )
    mine = idea("Is the bell worth it?", evidence=[desk.late, chosen], test=TEST)
    desk.decide(desk.pushed, state="parked", reason="Not this one")
    desk.kept.append_event(desk.boats, MapEvent("idea", mine, THE_OPERATOR, press=desk.named(), asked="bell"))
    said = {
        text: bench.preview(text=text)["text"]["blocked"]
        for text in (asked, "It rings once the whole hall is quiet.", "No, never wait for the bell")
    }
    assert list(said.values()) == ["private", "private", None]


def test_the_words_of_a_finding_in_a_notice_do_not_travel(desk, bench):
    """It is the first fact against a closed choice, and nobody read it against the case that the text is about."""
    told = "An ending was lost while the input was still queued"
    desk.against(2, desk.late)
    desk.tick()
    desk.against(0, desk.finding(told, at=int(desk.now)), reason="It never came.")
    desk.tick()
    questions = desk.act("next_questions", goal=desk.goal["id"], revisits=True)["questions"]
    asked = next({"id": q["id"], "kind": q["kind"], "ref": q["at_stake"]["ref"]} for q in questions if q["kind"] == "revisit")
    for _ in range(2):
        seen = bench.preview(asked, text=f"Look again: {told}.")
        assert (seen["text"]["blocked"], seen["key"]) == ("private", None)
        # The operator repeats it in an idea that no worker sees: the finding's words are still the finding's.
        mine = idea(told, evidence=[desk.late], test=TEST)
        desk.kept.append_event(desk.boats, MapEvent("idea", mine, THE_OPERATOR, press=desk.named(), asked="bell"))


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("Use the key sk-ant-api03-" + "a" * 40, "secret"),
        ("Look at goal-0123456789ab", "tracking"),
        ("Ask L-0123abcd", "tracking"),
        ("<lead-message go", "tracking"),
        ("y" * 1990, "long"),
        ("Keep the sound off.", "there"),
    ],
)
def test_a_text_that_may_not_travel_says_why_and_is_not_changed(bench, text, why):
    seen = bench.preview(target=STEP, text=text)
    assert (seen["text"]["now"], seen["text"]["blocked"], seen["key"]) == (text, why, None)
    bench.approve({**seen, "key": "sha256:" + "0" * 64}, status=400)
    assert bench.kept() == []


# ── An approval ───────────────────────────────────────────────────────────────────────────────────────────────────


def test_an_edit_is_reviewed_and_is_the_next_version(bench):
    seen = bench.preview(target=STEP)
    refused = bench.approve(seen, text=seen["text"]["now"] + " Quickly.", status=409)
    assert refused["code"] == "stale_rev" and refused["current"] == {
        "kind": "proposals",
        "proposal": seen["proposal"],
        "version": 0,
    }
    first = bench.approve(seen)["proposal"]
    edited = bench.preview(target=STEP, text=OURS)
    second = bench.approve(edited)["proposal"]
    assert [each["version"] for each in (first, second)] == [1, 2]
    (now,) = bench.kept()
    assert now["says"]["text"] == OURS and now["broken"] == []


def test_the_same_text_approved_again_is_one_version(desk, bench):
    seen = bench.preview()
    first = bench.approve(seen)
    again = bench.approve(seen)
    assert (first["replayed"], again["replayed"]) == (False, True)
    assert again["proposal"] == first["proposal"]
    assert len(desk.kept.read_as_of(desk.boats).own("proposals")) == 1


def test_a_replay_is_answered_though_it_no_longer_holds_and_says_so(desk, bench):
    seen = bench.preview()
    bench.approve(seen, press="press-once")
    desk.goal = desk.revise(desk.goal, title="Confirm at once")
    again = bench.approve(seen, press="press-once")
    assert again["replayed"] and again["proposal"]["broken"] == ["goal"]
    taken = bench.approve(seen, press="press-once", text="Something else", status=409)
    assert taken["code"] == "press_conflict"


def test_a_goal_that_changed_or_closed_since_the_preview_is_not_approved(desk, bench):
    seen = bench.preview()
    desk.goal = desk.revise(desk.goal, title="Confirm at once")
    assert bench.approve(seen, status=409)["code"] == "stale_rev"
    desk.goal = desk.revise(desk.goal, state="parked", reason="Later")
    assert bench.approve(seen, status=422)["code"] == "bad_transition"
    bench.preview(seen["question"], status=422)
    assert bench.kept() == []


def test_a_target_that_changed_finished_or_went_is_not_written_to(desk, bench):
    seen = bench.preview(target=STEP)
    bench.approve(seen)
    step = desk.plans.held[PLAN]["plan"]["steps"][0]
    step["notes"] = "Keep the sound on."
    assert bench.holds() == ["target"]
    assert bench.approve(seen, status=409)["code"] == "stale_rev"
    step["state"] = "done"
    assert bench.holds() == ["target"]
    assert bench.approve(seen, status=422)["code"] == "unknown_ref"
    assert bench.preview()["targets"] == []


def test_a_write_between_the_look_and_the_approval_is_looked_at_again(desk, bench, monkeypatch):
    seen, kept = bench.preview(), desk.kept.change_own

    def late(project, kind, change, **more):
        monkeypatch.setattr(desk.kept, "change_own", kept)
        desk.goal = desk.revise(desk.goal, title="Confirm at once")
        return kept(project, kind, change, **more)

    monkeypatch.setattr(desk.kept, "change_own", late)
    assert bench.approve(seen, status=409)["code"] == "stale_rev"
    assert bench.kept() == []


def test_with_no_evidence_that_opens_there_is_nothing_to_approve(desk, bench):
    asked = bench.question()
    desk.change(desk.late, coverage=REMOVED)
    refused = bench.preview(asked, status=422)  # the case asks nothing any more
    assert refused["code"] == "unknown_ref"


def test_no_goal_no_proposal(bench):
    asked = bench.asked("preview_followup")
    bench.ask({**asked, "goal": "goal-" + "f" * 12}, status=422)
    for gone in ("goal", "question", "target"):
        with pytest.raises(wire.MapInvalid) as refused:
            proposal_routes.check_proposal_request({name: value for name, value in asked.items() if name != gone})
        assert refused.value.at == "request" or refused.value.at.endswith(gone)


# ── Whether it holds ──────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (lambda desk, _: desk.revise(desk.goal, title="Confirm at once"), ["goal"]),
        (lambda desk, _: desk.decide(desk.pushed, state="parked", reason="Not now"), ["question"]),
        (lambda desk, _: desk.decide(desk.pushed, title="Would a bell do?"), ["question", "evidence"]),
        (lambda desk, _: desk.read(1, desk.trace("S3", "Another"), "supports"), ["evidence"]),
        (lambda _, patch: patch.setattr(near, "_report_held", lambda *_: False), ["access"]),
    ],
    ids=["goal", "question", "words", "evidence", "access"],
)
def test_an_approved_text_says_what_does_not_hold(desk, bench, monkeypatch, change, why):
    bench.approve(bench.preview())
    assert bench.holds() == []
    change(desk, monkeypatch)
    assert bench.holds() == why


def test_a_settled_card_or_a_new_rank_breaks_nothing(desk, bench):
    bench.approve(bench.preview())
    bench.suggests(PUSH, OTHER)
    desk.trace("S9", "Something else")
    assert bench.holds() == []


def test_what_was_purged_is_gone_from_the_text_too(desk, bench):
    bench.approve(bench.preview())
    report = desk.record(desk.late)["evidence"][0]
    desk.kept.purge_quotes(desk.boats, report)
    (now,) = bench.kept()
    assert now["says"] is None and "purged" in now["broken"]
    with desk.kept.db.read() as conn:
        assert not [row for row in conn.execute("SELECT quotes FROM map_quotes") if PUSH in (row["quotes"] or "")]


# ── A decline ─────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_decline_leaves_the_idea_the_goal_and_the_plan_as_they_are(desk, bench):
    before = desk.record(desk.pushed), desk.goals(), copy.deepcopy(desk.plans.held)
    seen = bench.preview(target=STEP)
    assert bench.kept() == []  # a preview keeps nothing, so closing it is nothing to undo
    bench.approve(seen)
    bench.decline(seen, 0, status=409)
    taken = bench.decline(seen, 1)["proposal"]
    assert (taken["act"], taken["version"], taken["says"], taken["evidence"]) == ("decline", 2, None, [])
    after = desk.record(desk.pushed), desk.goals(), desk.plans.held
    assert after[0] == before[0] and after[1]["goals"] == before[1]["goals"] and after[2] == before[2]
    assert bench.question() == seen["question"]
    assert bench.decline(seen, 2)["replayed"]
    assert bench.approve(bench.preview(target=STEP))["proposal"]["version"] == 3


def test_another_target_is_another_proposal_and_is_named(bench):
    bench.approve(bench.preview())
    seen = bench.preview(target=STEP)
    assert seen["kept"] is None
    assert [(each["act"], each["target"]) for each in seen["others"]] == [("approve", None)]


def test_a_reopened_branch_takes_no_slot_of_a_day(desk, bench):
    desk.against(2, desk.late)
    desk.tick()
    asked = next(
        {"id": each["id"], "kind": each["kind"], "ref": each["at_stake"]["ref"]}
        for each in desk.act("next_questions", goal=desk.goal["id"], revisits=True)["questions"]
        if each["kind"] == "revisit"
    )
    days, seen = bench.days(), bench.preview(asked, text=OURS)
    assert bench.approve(seen)["proposal"]["question"]["kind"] == "revisit"
    assert bench.holds() == [] and bench.days() == days


def test_a_rebuilt_index_keeps_what_a_purge_goes_by(desk, bench):
    bench.approve(bench.preview())
    with desk.kept.db.read() as conn:
        rows = [tuple(row) for row in conn.execute("SELECT * FROM map_index_cites ORDER BY rev, ref")]
    desk.kept.rebuild_index(desk.boats)
    with desk.kept.db.read() as conn:
        assert [tuple(row) for row in conn.execute("SELECT * FROM map_index_cites ORDER BY rev, ref")] == rows


# ── A real rack ───────────────────────────────────────────────────────────────────────────────────────────────────

CUE, LESSON = "a boat gets wet in rain", "Gull-feather hulls need wax along the grain before the second fold."


class Rack(Revisits):
    """The goal of a real project, whose case a saved report speaks against, and an idea that cites it."""

    plan_file = "docs/boats.plan.html"

    def set_out(self):
        self.report("S1", "The third boat sank.", "Fold a hull")
        project = self.begin()
        self.plan = self.plans.put(f"{self.rows[0]['path']}/{self.plan_file}", plan_with("1.1", "1.2"))["key"]
        says = {**sent(self.goal), "plans": [{"plan": self.plan, "step": "1.1"}]}
        of = {"goal": self.goal["id"], "if_rev": self.goal["rev"], "state": "active", "reason": None}
        self.goal = self.map_op("revise_goal", press="press-goal-2", **of, says=says)["goals"][0]
        found = [each for each in self.map.store.read_as_of(project).current() if each.get("kind") == "result"]
        self.wet_one = next(each["id"] for each in found if each["proof"]["kind"] == "report")
        self.reads(self.wet_one, "contradicts")
        self.clock.now += 60
        self.keep(project, PUSH, evidence=[self.wet_one], test=TEST)
        return self

    def reads(self, ref, verdict):
        said = {"ref": ref, "if_read": 0, "verdict": verdict, "reason": "It sank", "conditions": None}
        of = {"goal": self.goal["id"], "goal_rev": self.goal["rev"], "case": self.goal["cases"][0]["id"]}
        return self.map_op("read_case", press=f"press-read-{ref[-6:]}", **of, **said)

    def request(self, op, **more):
        (said,) = self.map_op("next_questions", goal=self.goal["id"])["questions"]
        question = {"id": said["id"], "kind": said["kind"], "ref": said["at_stake"]["ref"]}
        return {"op": op, "goal": self.goal["id"], "question": question, "target": None, **more}

    def holds(self):
        (one,) = self.map_op("proposals")["proposals"]
        return one["broken"]

    def everything_else(self):
        """Every row of the rack's file that is not the map's: runs, steps, questions, reviews, findings, lessons, fix jobs."""
        with self.runs.db.read() as conn:
            names = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
            kept = [name for name in names if not name.startswith(("map_", "sqlite_"))]
            return {name: [tuple(row) for row in conn.execute(f"SELECT * FROM {name}")] for name in kept}


@pytest.fixture
def rack(tmp_path, monkeypatch):
    built = Rack(tmp_path, monkeypatch)
    yield built.set_out()
    built.httpd.shutdown()
    built.httpd.server_close()


def test_an_approval_pressed_twice_starts_nothing(rack):
    before, sessions, plan = rack.everything_else(), copy.deepcopy(rack.live), rack.plans.get(rack.plan)
    assert {"lead_runs", "lead_steps", "lead_reviews", "review_audits", "fix_jobs"} <= before.keys()
    asked = rack.request("preview_followup", target={"plan": rack.plan, "step": "1.1"})
    seen = rack.map_op(**asked)
    assert [each["step"] for each in seen["targets"]] == ["1.1"]
    assert seen["text"]["draft"].splitlines()[-1] == f"Sources: report of step S1, run {rack.run_id}"
    press = {**asked, "op": "approve_text", "press": "press-hand-on", "key": seen["key"], "text": seen["text"]["now"]}
    first, again = rack.map_op(**press), rack.map_op(**press)
    assert (first["replayed"], again["replayed"]) == (False, True) and again["proposal"] == first["proposal"]
    assert rack.holds() == []
    assert (rack.everything_else(), rack.live, rack.plans.get(rack.plan)) == (before, sessions, plan)


def test_a_report_that_was_taken_away_or_changed_is_no_longer_carried(rack):
    asked = rack.request("preview_followup")
    seen = rack.map_op(**asked)
    rack.map_op(**{**asked, "op": "approve_text", "press": "press-hand-on", "key": seen["key"], "text": seen["text"]["now"]})
    (rack.folder / "S1.md").write_text("Another text.", encoding="utf-8")
    broken = rack.holds()
    assert broken and {"evidence", "access", "question"} & set(broken)


def test_words_of_a_lesson_do_not_travel(rack):
    lesson_of(rack, cue=CUE, lesson=LESSON)
    asked = rack.request("preview_followup")
    repeated = "Note that hulls need wax along the grain before the second fold, always."
    seen = rack.map_op(**asked, text=repeated)
    assert (seen["text"]["blocked"], seen["key"]) == ("lesson", None)
    press = {**asked, "op": "approve_text", "press": "press-lesson", "key": "sha256:" + "0" * 64, "text": repeated}
    refused = rack.map_op(**press, status=400)
    assert LESSON not in json.dumps(refused)


def test_a_lesson_that_is_kept_later_takes_an_approved_text_back(rack):
    asked = rack.request("preview_followup")
    text = "Note that hulls need wax along the grain before the second fold, always."
    seen = rack.map_op(**asked, text=text)
    rack.map_op(**{**asked, "op": "approve_text", "press": "press-hand-on", "key": seen["key"], "text": text})
    assert rack.holds() == []
    lesson_of(rack, cue=CUE, lesson=LESSON)
    assert rack.holds() == ["lesson"]


def test_the_earlier_words_of_a_lesson_do_not_travel_either(rack):
    """A step that was given them still knows them."""
    lesson_of(rack, cue=CUE, lesson=LESSON, kept_as="Dry the paper.")
    store = rack.map.tried.lessons
    assert [each["lesson"] for each in store.known(BOATS)] == ["Dry the paper."]
    seen = rack.map_op(**rack.request("preview_followup"), text="Hulls need wax along the grain before the second fold.")
    assert seen["text"]["blocked"] == "lesson"


def test_no_session_reads_or_changes_a_proposal(rack):
    asked = {"project": rack.project, **rack.request("preview_followup")}
    key, text = {"key": "sha256:" + "0" * 64}, {"text": "x"}
    asks = [
        asked,
        {"op": "proposals", "project": rack.project},
        {**asked, "op": "approve_text", "press": "press-not-you", **key, **text},
        {**asked, "op": "decline_text", "press": "press-not-you", "if_version": 0},
    ]
    events = rack.events()
    for request in asks:
        for pane, headers in ((PANE_OF["rs-dev-a"], {}), (PANE_OF["rs-dev-a"], OPERATOR), (None, PAGE)):
            response, body = rack.rack.call("POST", "/map", request, pane=pane, headers=headers)
            assert response.status == 403 and PUSH not in str(body), request["op"]
    assert rack.events() == events
