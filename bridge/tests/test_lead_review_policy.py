"""The reviews a LEAD run may have: allowed at its launch, bound to its run, and spent at most once each.

The service is the real one over fakes (`lead_fakes.py`), with the real ReviewService and store in the same file. The
reviewer is a script made here (`test_reviewer.py` `Bench`): no model, no login and no other host. The plan, the choices
and the states are `schemas/tests/fixtures/lead-reviews.json`, which the browser's schema replays too.
"""

from __future__ import annotations

import copy
import json
import sqlite3
import threading
from dataclasses import replace
from pathlib import Path

import pytest

from lead_fakes import H1, H2, build, ok, publish, worker_appears
from test_memory_routes import EVIL, build_rack
from test_reviewer import PACKETS, Bench, reported, stream
from tldrack import main as main_module
from tldrack import rack_db
from tldrack.decision_secret import SECRET_HEADER
from tldrack.findings import FindingStore
from tldrack.lead import runs as runs_module
from tldrack.lead.review_choice import ADOPTED_RUN, ChoiceRefused, choice_issue, clean_choice
from tldrack.lead.reviews import _Row, FINAL, LEAD_REVIEW_SKIP_REASONS, LeadReviews, ReviewCallbacks, RunEvidence, step_target
from tldrack.lead.runs import LeadError
from tldrack.plans import PlanStore
from tldrack.rack_db import RackDb
from tldrack.review_evidence import EvidenceRefused, PinnedEvidence, ReviewSources
from tldrack.review_service import UNAVAILABLE, ReviewService
from tldrack.review_store import NoReportEnd, ReviewStore
from tldrack.reviewer import ReviewSetup

FIXTURE = json.loads((Path(__file__).parents[2] / "schemas/tests/fixtures/lead-reviews.json").read_text(encoding="utf-8"))
PLAN = FIXTURE["plan"]
CHOICE = {
    "plan_version": PLAN["synced_at"],
    "steps": ["1.2", "1.3"],
    "final": True,
    "model": "opus",
    "calls_max": 5,
    "list_usd_max": 0.5,
    "wait_seconds": 60,
}
S2, S3 = step_target("1.2"), step_target("1.3")
H3, H4 = "3" * 40, "4" * 40
DIGEST = "sha256:" + "d" * 64
WAIT = 20.0
#: What a packet and an answer say. None of it may be in the run's state, its events or its log.
PRIVATE = "zebra-lantern"

CLIENT = """
here = {here!r}
open(here + "/launches", "a").write(" ".join(sys.argv[1:]).replace("\\n", " ") + "\\n")
while os.path.exists(here + "/hold"):
    time.sleep(0.01)
read = [packet["evidence"][0]["id"]]
answer = dict(concerns=[], coverage=[
    dict(task=task["id"], verdict="held", checked={private!r}, evidence=read) for task in packet["tasks"]])
out({printed!r}.replace('"ANSWER"', json.dumps(answer)))
"""


class Policy:
    """One bridge's LEAD service and reviewer on one rack file, and the operator's page."""

    def __init__(self, tmp_path: Path) -> None:
        self.bench = Bench(tmp_path)
        self.folder = tmp_path
        (tmp_path / "launches").write_text("")
        self.bench.does(CLIENT.format(here=str(tmp_path), private=PRIVATE, printed=stream("ANSWER")))
        self.on = True
        self.setup = self.bench.setup
        self.log: list[str] = []
        self.asked = 0
        self.plan = copy.deepcopy(PLAN)
        self.service, self.fake, self.clock = build(tmp_path)
        self.service.bridge = replace(self.service.bridge, plan_for_path=self.mirrored)
        self.open()

    def open(self) -> None:
        """The reviewer of a bridge that starts now: the first, or the next one on the same file."""
        self.reviewer = ReviewService(
            ReviewStore(self.service.runs.db, clock=self.clock),
            ReviewSources(rows=list, conversation_of=lambda _session: None, transcripts=None, checklists=None),  # type: ignore[arg-type]
            self._setup,
            FindingStore(self.service.runs.db),
            on=lambda: self.on,
            findings_on=lambda: False,
        )
        self.reviews = LeadReviews(
            self.service.runs,
            self.reviewer,
            plan_of=lambda key: self.plan if self.plan and key == self.plan["key"] else None,
            clock=self.clock,
            log=self.log.append,
        )
        self.service.reviews = self.reviews

    def restart(self) -> None:
        """What a starting bridge does."""
        self.open()
        main_module.open_reviews(self.reviewer, self.reviews)

    def _setup(self) -> ReviewSetup:
        self.asked += 1
        return self.setup()

    def mirrored(self, path: object) -> dict | None:
        return self.plan if self.plan is not None and path == self.plan["path"] else None

    # ── The operator and the lead ──

    def launch(self, **more) -> tuple[int, dict]:
        return self.service.handle("launch", {"profile": "auto", "plan_path": PLAN["path"], **more}, None)

    def start(self, lead: str, plan_path: str = PLAN["path"], plan: dict | None = None, **more) -> dict:
        body = {"title": "T", "plan_path": plan_path, "plan_text": json.dumps(plan or PLAN["plan"]), **more}
        return ok(self.service.handle("start", body, lead))

    def run(self, **choice) -> tuple[str, str]:
        """A run with the operator's approval: (its lead's session, its id)."""
        lead = ok(self.launch(reviews={**CHOICE, **choice}))["session"]
        return lead, self.start(lead)["run"]

    def worker(self, lead: str, run_id: str, step: str = "S1", plan_step: str = "1.2", kind: str = "change") -> str:
        given = {"id": step, "title": f"step {step}", "brief": "b", "plan_step": plan_step, "kind": kind}
        ok(self.service.handle("step", {"steps": [given]}, lead))
        ok(self.service.handle("spawn", {"step": step}, lead))
        return worker_appears(self.service, self.fake, lead, step, run_id)

    # ── What a mode of a later step does ──

    def evidence(self, revision: str) -> RunEvidence:
        packet = copy.deepcopy(PACKETS["code"])
        packet["target"].update(revision=revision, turn=f"turn-{revision[-8:]}")
        return RunEvidence(PinnedEvidence(packet, DIGEST, {}, self.clock()), "wt-invented", lambda: False)

    def review(self, run_id: str, target: str, revision: str) -> dict:
        reserved = self.reviews.reserve_review(run_id, target, revision)
        assert reserved is not None
        self.reviews.send_review(reserved, lambda: self.evidence(revision))
        return self.reviews.wait_review(reserved)

    def served(self, run_id: str) -> dict:
        """The run as `/lead/state` serves it, ended or not."""
        state = self.service.state_view()
        return next(run for run in state["runs"] + state["ended_runs"] if run["id"] == run_id)

    def view(self, run_id: str) -> dict | None:
        return self.served(run_id)["reviews"]

    def unbound(self, run_id: str) -> str | None:
        return self.served(run_id)["reviews_unbound"]

    @property
    def launches(self) -> list[str]:
        return (self.folder / "launches").read_text().splitlines()

    def hold(self, held: bool = True) -> None:
        (self.folder / "hold").touch() if held else (self.folder / "hold").unlink(missing_ok=True)

    def rows(self) -> list[tuple]:
        with self.service.runs.db.read() as conn:
            return [tuple(row) for row in conn.execute("SELECT * FROM lead_reviews ORDER BY seq")]


@pytest.fixture
def policy(tmp_path):
    made = Policy(tmp_path)
    yield made
    made.hold(False)
    made.reviewer.stop()


# ── The choice, on the wire's own cases ──────────────────────────────────────


@pytest.mark.parametrize("case", [case for case in FIXTURE["launches"] if "reviews" in case["request"]], ids=lambda c: c["note"])
def test_every_choice_of_the_wire_is_taken_as_it_is(case):
    choice = clean_choice(case["request"]["reviews"])
    assert choice == case["request"]["reviews"] and choice_issue(choice, PLAN) is None


@pytest.mark.parametrize("case", FIXTURE["invalid_choices"], ids=lambda c: c["why"])
def test_every_choice_the_wire_refuses_is_refused(case):
    with pytest.raises(ChoiceRefused):
        clean_choice(case["reviews"])


@pytest.mark.parametrize("value", [None, [], "opus", {**CHOICE, "blocks_merge": True}, {**CHOICE, "steps": [["1.2"]]}])
def test_what_is_no_choice_is_refused(value):
    with pytest.raises(ChoiceRefused):
        clean_choice(value)


@pytest.mark.parametrize("case", FIXTURE["plan_refusals"], ids=lambda c: c["why"])
def test_a_choice_is_held_to_the_plan_in_the_wires_words(case):
    assert choice_issue(clean_choice(case["choice"]), PLAN) == case["issue"]


# ── The launch ───────────────────────────────────────────────────────────────


def test_a_launch_that_names_no_reviews_makes_no_call_to_the_reviewer(policy):
    body = ok(policy.launch())
    assert "reviews" not in body
    started = policy.start(body["session"])
    assert "reviews" not in started and "reviews_unbound" not in started and "eview" not in started["text"]
    lead, run_id = body["session"], started["run"]
    calls: list[str] = []
    policy.reviews._callbacks = ReviewCallbacks(*(lambda event: calls.append(event.target) for _ in range(5)))
    worker = policy.worker(lead, run_id)
    ok(policy.service.handle("ready", {"head": H1, "title": "t", "body": "b"}, worker))
    assert policy.reviews.reserve_review(run_id, S2, H1) is None and policy.reviews.reserve_review(run_id, FINAL, DIGEST) is None
    assert policy.reviews.skip_review(run_id, S2, H1, "ambiguous_step") is None
    assert policy.unbound(run_id) is None, "nothing was chosen, so nothing was lost"
    assert policy.view(run_id) is None and calls == [] and policy.asked == 0 and policy.launches == [] and policy.rows() == []


def test_an_approved_choice_reaches_the_run_it_was_made_for(policy):
    body = ok(policy.launch(reviews=CHOICE))
    assert body["reviews"] == CHOICE
    started = policy.start(body["session"])
    assert started["reviews"] == CHOICE and "steps 1.2, 1.3 and the finished run" in started["text"]
    assert policy.view(started["run"]) == {"choice": CHOICE, "calls_used": 0, "summaries": []}
    assert policy.unbound(started["run"]) is None
    assert policy.asked == 0, "an approval alone asks nothing of the reviewer"


def test_with_the_switch_off_a_launch_that_names_reviews_starts_nothing(policy):
    policy.on = False
    status, body = policy.launch(reviews=CHOICE)
    assert (status, body["error"]) == (503, UNAVAILABLE["off"])
    assert policy.fake.spawned == [] and policy.service.runs.lead_identities() == set() and policy.rows() == []
    assert ok(policy.launch())["ok"], "a launch that names none does not ask for the switch"


@pytest.mark.parametrize(
    ("more", "status", "says"),
    [
        ({"reviews": {**CHOICE, "calls_max": 6}}, 400, "calls_max is 1 to 5"),
        ({"reviews": None}, 400, "exactly the fields"),
        ({"reviews": {**CHOICE, "plan_version": 1.0}}, 409, "the plan has changed"),
        ({"reviews": {**CHOICE, "steps": ["9.9"]}}, 409, "the plan has no step 9.9"),
        ({"reviews": CHOICE, "plan_path": None}, 400, "reviews are chosen from a plan"),
        ({"reviews": CHOICE, "plan_path": "/work/app/docs/other.html"}, 400, "reviews are chosen from a plan"),
    ],
)
def test_a_choice_that_does_not_hold_starts_no_lead(policy, more, status, says):
    answered, body = policy.launch(**more)
    assert answered == status and says in body["error"]
    assert policy.fake.spawned == [] and policy.service.runs.lead_identities() == set()


def test_a_service_with_no_reviewer_refuses_the_choice(tmp_path):
    service, fake, _ = build(tmp_path)
    status, _body = service.handle("launch", {"profile": "auto", "reviews": CHOICE}, None)
    assert status == 503 and fake.spawned == []


def test_a_failed_spawn_leaves_no_approval(policy):
    policy.service.bridge = replace(policy.service.bridge, spawn=lambda *_a, **_k: (503, {"error": "no CLI"}))
    assert policy.launch(reviews=CHOICE)[0] == 503
    assert policy.service.runs.lead_identities() == set()


# ── Over HTTP: whose choice it is ────────────────────────────────────────────


def test_only_the_operators_page_starts_a_lead_with_or_without_reviews(tmp_path, monkeypatch):
    plans = PlanStore(tmp_path / "plans")
    rack, httpd = build_rack(tmp_path, monkeypatch, plans=plans)
    try:
        assert rack.handler.lead.reviews._service is rack.handler.reviews, "one reviewer for a press and for a run"
        plugged = rack.handler.lead.reviews._callbacks
        assert ReviewCallbacks().ready not in (plugged.ready, plugged.report, plugged.before), "a chosen step is reviewed"
        heard: list[dict] = []
        monkeypatch.setattr(
            rack.handler.lead, "handle", lambda _verb, payload, *_rest: (heard.append(payload), (201, {"ok": True}))[1]
        )
        key = plans.put(PLAN["path"], PLAN["plan"])["key"]
        page = {"Origin": "http://127.0.0.1:7791"}
        secret = {SECRET_HEADER: "s" * 43}
        asked = {"profile": "auto", "plan": key, "reviews": CHOICE}
        for headers in ({}, page, secret, {**page, SECRET_HEADER: "x" * 43}, {**EVIL, **secret}):
            for body in (*({**asked, "reviews": reviews} for reviews in (CHOICE, None, {})), {"profile": "auto"}):
                response, _ = rack.call("POST", "/lead/launch", body, headers=headers)
                assert response.status == 403, headers
            assert rack.call("POST", "/lead/models", {"model": "opus"}, headers=headers)[0].status == 403, headers
        assert heard == []
        response, text = rack.call(
            "POST", "/lead/launch", {**asked, "plan_path": "/work/forged.html"}, headers={**page, **secret}
        )
        assert response.status == 201, text
        assert heard == [{"profile": "auto", "reviews": CHOICE, "plan_path": PLAN["path"]}], "the path is the mirror's"
        assert rack.call("POST", "/lead/launch", {"profile": "auto"}, headers={**page, **secret})[0].status == 201
        preflight = {**page, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": SECRET_HEADER}
        response, _ = rack.call("OPTIONS", "/lead/launch", headers=preflight)
        assert SECRET_HEADER.lower() in response.getheader("Access-Control-Allow-Headers").lower()
    finally:
        httpd.shutdown()
        httpd.server_close()


# ── The run it is bound to ───────────────────────────────────────────────────


def test_a_run_on_another_plan_gets_no_reviews_and_says_so(policy):
    lead = ok(policy.launch(reviews=CHOICE))["session"]
    started = policy.start(lead, "/work/app/docs/other.html")
    assert started["reviews_unbound"] == "they were chosen for another plan" in started["text"]
    assert policy.view(started["run"]) is None and policy.reviews.reserve_review(started["run"], S2, H1) is None
    assert policy.unbound(started["run"]) == "they were chosen for another plan", "the operator is told too"
    ok(policy.service.handle("end", {}, lead))
    lead_id = next(iter(policy.service.runs.lead_identities()))
    again = policy.service.runs.start(
        lead_identity=lead_id, lead_session=lead, profile=None, title="T", plan_path=PLAN["path"], plan_text=json.dumps(PLAN["plan"]),
        run_dir=lambda run_id: policy.folder / run_id, plan_key=PLAN["key"],
    )  # fmt: skip
    assert again["reviews"] is None and "first run" in again["reviews_unbound"] == policy.unbound(again["id"])


def test_a_plan_that_lost_a_chosen_step_before_the_start_binds_nothing(policy):
    lead = ok(policy.launch(reviews=CHOICE))["session"]
    plan = copy.deepcopy(PLAN["plan"])
    plan["steps"] = [step for step in plan["steps"] if step["id"] in ("1.1", "1.2")]
    assert policy.start(lead, plan=plan)["reviews_unbound"] == "the plan has no step 1.3 any more"


def test_a_tick_between_the_launch_and_the_start_changes_nothing(policy):
    lead = ok(policy.launch(reviews=CHOICE))["session"]
    policy.plan["synced_at"] += 5
    assert policy.start(lead)["reviews"] == CHOICE


def test_a_boundary_short_of_every_chosen_step_binds_nothing(policy):
    lead = ok(policy.launch(reviews={**CHOICE, "final": False}))["session"]
    assert "boundary" in policy.start(lead, through_wave=1)["reviews_unbound"]


def test_a_resume_keeps_its_runs_reviews_and_cannot_name_others(policy):
    lead, run_id = policy.run()
    policy.fake.drop(lead)
    status, body = policy.launch(resume=run_id, reviews={**CHOICE, "steps": ["1.5"]})
    assert status == 400 and "RESUME keeps" in body["error"]
    assert ok(policy.launch(resume=run_id))["reviews"] == CHOICE
    assert policy.view(run_id)["choice"] == CHOICE


def test_a_resume_of_a_run_with_none_gets_none(policy):
    lead = ok(policy.launch())["session"]
    run_id = policy.start(lead)["run"]
    policy.fake.drop(lead)
    assert "reviews" not in ok(policy.launch(resume=run_id))
    assert policy.view(run_id) is None


@pytest.mark.parametrize("approved", [True, False])
def test_an_adoption_never_brings_or_takes_reviews(policy, approved):
    lead = ok(policy.launch(**({"reviews": CHOICE} if approved else {})))["session"]
    run_id = policy.start(lead)["run"]
    if approved:
        assert policy.review(run_id, S2, H1)["state"] == "finished"
    policy.fake.drop(lead)
    fresh = ok(policy.launch(reviews={**CHOICE, "steps": ["1.5"]}))["session"]
    adopted = ok(policy.service.handle("adopt", {"run": run_id}, fresh))
    assert adopted["reviews_unbound"] == ADOPTED_RUN == policy.unbound(run_id) and ADOPTED_RUN in adopted["text"]
    view = policy.view(run_id)
    assert (view and view["choice"]) == (CHOICE if approved else None), "the adopter's own approval is not the run's"
    assert policy.reviews.reserve_review(run_id, step_target("1.5"), H1) is None
    if approved:
        again = policy.reviews.reserve_review(run_id, S2, H1)
        assert again is not None and not again.new and len(policy.launches) == 1


def test_only_a_lead_whose_reviews_no_run_had_brings_unused_ones_to_an_adoption(policy):
    runs = policy.service.runs
    before = runs.lead_identities()
    lead = ok(policy.launch(reviews=CHOICE))["session"]
    (identity,) = runs.lead_identities() - before
    assert runs.unused_reviews(identity) == ADOPTED_RUN
    policy.start(lead)
    assert runs.unused_reviews(identity) is None, "its own run had them"
    ok(policy.launch())
    (other,) = runs.lead_identities() - before - {identity}
    assert runs.unused_reviews(other) is None, "it was launched with none"


def test_what_was_approved_is_never_written_again(policy):
    _lead, run_id = policy.run()
    policy.review(run_id, S2, H1)
    for change in (
        "UPDATE lead_runs SET reviews = NULL",
        "UPDATE lead_sessions SET reviews = NULL",
        "UPDATE lead_reviews SET state = 'reserved', audit = NULL",
        "DELETE FROM lead_reviews",
    ):
        with pytest.raises(sqlite3.DatabaseError), policy.service.runs.db.write() as conn:
            conn.execute(change)


def test_a_file_from_before_reads_as_manual_only(tmp_path):
    path = tmp_path / "rack.sqlite"
    (rung,) = [n for n, script in enumerate(rack_db.MIGRATIONS) if "CREATE TABLE lead_reviews " in script]
    with sqlite3.connect(path) as conn:
        for step, script in enumerate(rack_db.MIGRATIONS[:rung]):
            conn.executescript(script)
            conn.execute(f"PRAGMA user_version = {step + 1}")
        conn.execute(
            "INSERT INTO lead_sessions (identity, session, profile, launched_at, merge, runner_trial) VALUES ('i','s','a',1,'manual',0)"
        )
    runs = runs_module.LeadRuns(RackDb(path))
    assert runs.approved_reviews("i") is None and LeadReviews(runs).recover() == 0


# ── One reservation ──────────────────────────────────────────────────────────


def test_one_review_is_sent_with_the_approved_limits(policy):
    _lead, run_id = policy.run()
    summary = policy.review(run_id, S2, H1)
    assert (summary["state"], summary["list_usd"], summary["counts"]["unproven"]) == ("finished", 0.09, 0)
    assert summary["target"] == {"kind": "step", "step": "1.2"} and summary["revision"] == H1
    (launch,) = policy.launches
    assert "--max-budget-usd 0.5" in launch and "--model opus" in launch
    assert policy.view(run_id) == {"choice": CHOICE, "calls_used": 1, "summaries": [summary]}


def test_a_target_nobody_chose_is_never_reserved(policy):
    _lead, run_id = policy.run(final=False)
    for target in (step_target("1.5"), step_target("1"), FINAL, "1.2"):
        assert policy.reviews.reserve_review(run_id, target, H1) is None
    with pytest.raises(ValueError):
        policy.reviews.reserve_review(run_id, S2, "main")
    with pytest.raises(LeadError):
        policy.reviews.reserve_review("R0-none", S2, H1)
    assert policy.rows() == [] and policy.asked == 0


def test_duplicate_events_at_once_reserve_one_call(policy):
    _lead, run_id = policy.run()
    gate, made = threading.Barrier(6), []

    def deliver() -> None:
        gate.wait()
        reserved = policy.reviews.reserve_review(run_id, S2, H1)
        made.append(reserved)
        policy.reviews.send_review(reserved, lambda: policy.evidence(H1))

    threads = [threading.Thread(target=deliver) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sum(reserved.new for reserved in made) == 1 and len({reserved.seq for reserved in made}) == 1
    assert policy.reviews.wait_review(made[0])["state"] == "finished"
    assert len(policy.launches) == 1 and policy.view(run_id)["calls_used"] == 1


def test_the_budget_is_spent_and_then_nothing_more_is_sent(policy):
    _lead, run_id = policy.run(steps=["1.2"], final=False, calls_max=2)
    for revision in (H1, H2):
        assert policy.review(run_id, S2, revision)["state"] == "finished"
    third = policy.review(run_id, S2, H3)
    assert (third["state"], third["reason"]) == ("skipped", "calls_used")
    assert len(policy.launches) == 2 and policy.view(run_id)["calls_used"] == 2


def test_early_rework_cannot_use_the_calls_the_others_still_need(policy):
    _lead, run_id = policy.run(calls_max=4)  # two steps and the final review, and one call to spare
    assert [policy.review(run_id, S2, revision)["state"] for revision in (H1, H2)] == ["finished", "finished"]
    assert policy.review(run_id, S2, H3)["reason"] == "calls_used", "the two left are 1.3's and the final review's"
    assert policy.review(run_id, S3, H4)["state"] == "finished" and policy.review(run_id, FINAL, DIGEST)["state"] == "finished"
    assert policy.view(run_id)["calls_used"] == 4


def test_a_chosen_step_the_plan_dropped_keeps_no_call(policy):
    _lead, run_id = policy.run(final=False, calls_max=2)
    policy.review(run_id, S2, H1)
    next(step for step in policy.plan["plan"]["steps"] if step["id"] == "1.3")["state"] = "dropped"
    assert policy.review(run_id, S2, H2)["state"] == "finished"
    assert policy.review(run_id, S3, H1)["reason"] == "plan_changed"


@pytest.mark.parametrize("change", ["gone", "forgotten"])
def test_a_plan_that_changed_since_skips_the_step(policy, change):
    _lead, run_id = policy.run()
    if change == "gone":
        policy.plan["plan"]["steps"] = [step for step in policy.plan["plan"]["steps"] if step["id"] != "1.2"]
    else:
        policy.plan = None
    assert policy.review(run_id, S2, H1)["reason"] == "plan_changed"
    assert policy.view(run_id)["calls_used"] == 0 and policy.launches == []


def test_a_held_run_reserves_nothing_and_goes_on_after_it(policy):
    lead, run_id = policy.run()
    ok(policy.service.handle("hold", {"reason": "stop here"}, lead))
    assert policy.reviews.reserve_review(run_id, S2, H1) is None
    assert policy.reviews.skip_review(run_id, S2, H1, "ambiguous_step") is None and policy.rows() == []
    ok(policy.service.handle("resume", {"operator_said": "go on"}, lead))
    assert policy.review(run_id, S2, H1)["state"] == "finished"


def test_an_ended_run_reserves_nothing(policy):
    lead, run_id = policy.run()
    ok(policy.service.handle("end", {}, lead))
    assert policy.reviews.reserve_review(run_id, FINAL, DIGEST) is None


@pytest.mark.parametrize("when", ["before the audit", "before it is sent"])
def test_a_hold_that_lands_during_the_dispatch_stops_it(policy, when):
    lead, run_id = policy.run()
    reserved = policy.reviews.reserve_review(run_id, S2, H1)

    def hold() -> bool:
        ok(policy.service.handle("hold", {"reason": "stop here"}, lead))
        return False

    def evidence() -> RunEvidence:
        found = policy.evidence(H1)
        if when == "before the audit":
            hold()
            return found
        return replace(found, moved=hold)

    policy.reviews.send_review(reserved, evidence)
    summary = policy.reviews.wait_review(reserved)
    assert (summary["state"], summary["reason"], summary["sent"]) == ("incomplete", "interrupted", False)
    assert policy.view(run_id)["calls_used"] == 0 and policy.launches == []


# ── What stops it, and what that uses ────────────────────────────────────────


def _changed(**fields):
    return lambda policy: setattr(policy, "setup", lambda: policy.bench.setup(**fields))


@pytest.mark.parametrize(
    ("reason", "change"),
    [
        ("off", lambda policy: setattr(policy, "on", False)),
        ("no_login", _changed(login=None)),
        ("login_refused", _changed(login=None, login_refused=True)),
        ("plan_unknown", _changed(usage=lambda _account: None)),
        ("plan_window", _changed(usage=lambda _account: reported(99.0, 5.0))),
        ("client_version", _changed(client=None)),
    ],
)
def test_what_the_reviewers_own_check_refuses_is_skipped_and_uses_no_call(policy, reason, change):
    _lead, run_id = policy.run()
    change(policy)
    summary = policy.review(run_id, S2, H1)
    assert (summary["state"], summary["reason"]) == ("skipped", reason)
    assert policy.view(run_id)["calls_used"] == 0 and policy.launches == []


def test_a_switch_that_goes_off_after_the_reservation_sends_nothing(policy):
    _lead, run_id = policy.run()
    reserved = policy.reviews.reserve_review(run_id, S2, H1)
    policy.on = False
    policy.reviews.send_review(reserved, lambda: policy.evidence(H1))
    assert policy.reviews.wait_review(reserved)["reason"] == "off"
    assert policy.view(run_id)["calls_used"] == 0 and policy.launches == []


def test_a_plan_reading_that_goes_stale_after_the_reservation_sends_nothing(policy):
    _lead, run_id = policy.run()
    reserved = policy.reviews.reserve_review(run_id, S2, H1)
    _changed(usage=lambda _account: None)(policy)
    policy.reviews.send_review(reserved, lambda: policy.evidence(H1))
    summary = policy.reviews.wait_review(reserved)
    assert (summary["state"], summary["reason"], summary["sent"]) == ("incomplete", "plan_unknown", False)
    assert policy.view(run_id)["calls_used"] == 0 and policy.launches == []


def test_evidence_that_cannot_be_had_gives_the_call_back(policy):
    _lead, run_id = policy.run()

    def missing() -> RunEvidence:
        raise EvidenceRefused("unknown_session", "evidence_missing", PRIVATE)

    reserved = policy.reviews.reserve_review(run_id, S2, H1)
    policy.reviews.send_review(reserved, missing)
    summary = policy.reviews.wait_review(reserved)
    assert (summary["reason"], summary["sent"], summary["review"]) == ("evidence_missing", False, None)
    broken = policy.reviews.reserve_review(run_id, S3, H1)
    with pytest.raises(ZeroDivisionError):
        policy.reviews.send_review(broken, lambda: 1 / 0)  # type: ignore[arg-type,return-value]
    assert policy.view(run_id)["calls_used"] == 0 and policy.launches == []


def test_the_lead_waits_no_longer_than_approved_and_reads_the_result_later(policy):
    _lead, run_id = policy.run()
    policy.hold()
    reserved = policy.reviews.reserve_review(run_id, S2, H1)
    policy.reviews.send_review(reserved, lambda: policy.evidence(H1))
    (pending,) = policy.view(run_id)["summaries"]
    assert pending["state"] == "pending" and pending["until"] == policy.clock() + CHOICE["wait_seconds"]
    while not policy.launches:
        threading.Event().wait(0.01)
    policy.clock.now += CHOICE["wait_seconds"]
    over = policy.reviews.wait_review(reserved)
    assert (over["state"], over["reason"], over["sent"]) == ("incomplete", "wait_over", True)
    policy.hold(False)
    assert policy.reviewer.wait(WAIT)
    assert policy.view(run_id)["summaries"][0]["state"] == "finished"


def test_a_report_that_is_already_there_costs_the_run_nothing(policy):
    _lead, first = policy.run()
    policy.review(first, S2, H1)
    _lead, second = policy.run()
    assert policy.review(second, S2, H1)["state"] == "finished"
    assert policy.view(second)["calls_used"] == 0 and policy.view(first)["calls_used"] == 1 and len(policy.launches) == 1


# ── A restart ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("sent", [False, True])
def test_an_interrupted_dispatch_is_never_sent_again(policy, sent):
    """The bridge stopped with an audit made, or sent: its thread is gone and only the file is left."""
    _lead, run_id = policy.run()
    reserved = policy.reviews.reserve_review(run_id, S2, H1)
    store = policy.reviewer.store
    target = policy.evidence(H1).pinned.packet["target"]
    made = store.claim(
        target, label="wt-invented", model="opus", bind=lambda c, a, new: policy.reviews._bind(c, reserved, a, new)
    )
    store.pin(made.review.id, DIGEST)
    if sent:
        assert store.send(made.review.id).changed
    policy.restart()
    (summary,) = policy.view(run_id)["summaries"]
    assert (summary["reason"], summary["sent"], summary["review"]) == ("interrupted", sent, made.review.id)
    assert policy.view(run_id)["calls_used"] == int(sent), "a call that may have been made stays used"
    assert policy.review(run_id, S2, H1) == summary and policy.launches == []


def test_a_reservation_with_no_audit_ends_at_the_restart(policy):
    _lead, run_id = policy.run()
    policy.reviews.reserve_review(run_id, S2, H1)
    assert policy.view(run_id)["calls_used"] == 1
    policy.restart()
    (summary,) = policy.view(run_id)["summaries"]
    assert (summary["reason"], summary["sent"], summary["review"]) == ("interrupted", False, None)
    assert policy.reviews.reserve_review(run_id, S2, H1).new is False and policy.view(run_id)["calls_used"] == 0
    assert policy.reviews.recover() == 0


def test_a_starting_bridge_ends_what_the_last_one_reserved_and_starts_without_it(policy, capsys):
    _lead, run_id = policy.run()
    policy.reviews.reserve_review(run_id, S2, H1)
    main_module.open_reviews(policy.reviewer, policy.reviews)
    assert policy.view(run_id)["summaries"][0]["reason"] == "interrupted"

    class Locked:
        def recover(self) -> int:
            raise sqlite3.OperationalError(PRIVATE)

    main_module.open_reviews(policy.reviewer, Locked())  # type: ignore[arg-type]
    said = capsys.readouterr().err
    assert "could not be recovered (OperationalError)" in said and PRIVATE not in said


# ── The LEAD's verbs ─────────────────────────────────────────────────────────


@pytest.fixture
def heard(policy):
    """Every callback, named; each fails after it was heard, as a broken review would."""
    events: list[tuple] = []

    def named(moment: str):
        def callback(event) -> None:
            events.append((moment, event.target, event.revision))
            raise RuntimeError(PRIVATE)

        return callback

    policy.reviews._callbacks = ReviewCallbacks(**{name: named(name) for name in ("ready", "report", "merge", "close", "end")})
    return events


def test_each_verb_tells_its_callback_once_and_a_broken_one_stops_nothing(policy, heard):
    lead, run_id = policy.run()
    worker = policy.worker(lead, run_id)
    ok(policy.service.handle("ready", {"head": H1, "title": "t", "body": "b"}, worker))
    branch = policy.service.runs.step(run_id, "S1")["branch"]
    publish(policy.fake, branch)
    policy.fake.gh.open_pr(branch)
    policy.service.tick()
    ok(policy.service.handle("merge-mode", {"lead": lead, "merge": "auto"}, None))
    assert policy.service.handle("end", {}, lead)[0] == 409, "an end that is refused is no moment to review"
    ok(policy.service.handle("merge", {"step": "S1"}, lead))
    ok(policy.service.handle("close", {"step": "S1"}, lead))
    ok(policy.service.handle("end", {}, lead))
    assert heard == [("ready", S2, H1), ("merge", S2, H1), ("close", S2, H1), ("end", FINAL, None)]
    assert len(policy.log) == 4 and not any(PRIVATE in line for line in policy.log)


def test_a_report_step_is_named_by_its_reports_digest(policy, heard):
    lead, run_id = policy.run()
    worker = policy.worker(lead, run_id, kind="report")
    ok(policy.service.handle("report", {"text": "# Found\n"}, worker))
    ((moment, target, revision),) = heard
    assert (moment, target) == ("report", S2)
    assert revision == f"sha256:{policy.service.runs.step(run_id, 'S1')['report_sha256']}"


def test_a_step_that_was_not_chosen_is_told_to_nobody(policy, heard):
    lead, run_id = policy.run(final=False)
    worker = policy.worker(lead, run_id, plan_step="1.5")
    ok(policy.service.handle("ready", {"head": H1, "title": "t", "body": "b"}, worker))
    assert heard == []


# ── What the state says ──────────────────────────────────────────────────────


def _store_state(policy, state: dict) -> str:
    """The rows and audits a fixture's state is read from."""
    reviews = state["reviews"]
    lead = ok(policy.launch(reviews={**reviews["choice"], "plan_version": PLAN["synced_at"]}))["session"]
    run_id = policy.start(lead)["run"]
    store = policy.reviewer.store
    for n, said in enumerate(reversed(reviews["summaries"])):
        target = FINAL if said["target"]["kind"] == "final" else step_target(said["target"]["step"])
        if said["state"] == "skipped":
            policy.reviews.skip_review(run_id, target, said["revision"], said["reason"])
            continue
        reserved = policy.reviews.reserve_review(run_id, target, said["revision"])
        assert reserved.new
        if said["review"] is None:
            continue
        about = {**policy.evidence(said["revision"]).pinned.packet["target"], "turn": f"turn-{n}"}
        object.__setattr__(store, "new_id", lambda review=said["review"]: review)
        store.claim(about, label="wt", model="opus", bind=lambda c, a, new, r=reserved: policy.reviews._bind(c, r, a, new))
        store.pin(said["review"], DIGEST)
        if said.get("sent", True):
            store.send(said["review"])
        if said["state"] == "incomplete" and said["reason"] not in ("wait_over", "missing_proof"):
            store.finish(said["review"], NoReportEnd(said["reason"]))
        elif said["state"] == "finished" or said.get("reason") == "missing_proof":
            with store.db.write() as conn:
                ended = ("incomplete", "missing_proof") if said["counts"]["unproven"] else ("complete", None)
                usage = json.dumps({"list_usd": said["list_usd"]})
                conn.execute(
                    "UPDATE review_audits SET state = ?, reason = ?, ended_at = ?, usage = ?, counts = ? WHERE id = ?",
                    (*ended, policy.clock(), usage, json.dumps(said["counts"]), said["review"]),
                )
    return run_id


#: States this bridge cannot come to: an audit is never made or lost apart from its row, no call is reserved past the limit,
#: and the final review's call is kept for it.
ELSEWHERE = ("one lost its audit in a restart", "use past the limit", "the final review found no call left")


@pytest.mark.parametrize(
    "state",
    [state for state in FIXTURE["states"] if not any(word in state["note"] for word in ELSEWHERE)],
    ids=lambda s: s["note"],
)
def test_the_state_reads_as_the_wires_own_examples(policy, state):
    run_id = _store_state(policy, state)
    view = policy.view(run_id)
    timeless = [{name: value for name, value in said.items() if name not in ("at", "until")} for said in view["summaries"]]
    wanted = [{name: value for name, value in s.items() if name not in ("at", "until")} for s in state["reviews"]["summaries"]]
    assert timeless == wanted and view["calls_used"] == state["reviews"]["calls_used"]


def test_a_row_whose_audit_is_lost_reads_as_sent_and_keeps_its_call():
    """No code here loses one, so the wire's example is read from a row made by hand."""
    (state,) = [state for state in FIXTURE["states"] if "lost its audit" in state["note"]]
    lost = next(said for said in state["reviews"]["summaries"] if said["review"] is None)
    at = lost["at"]
    row = _Row(1, S2, lost["revision"], "bound", None, "audit-000000000009", True, at, at + 300, None)
    assert row.wire(at) == lost and row.uses_call


def test_of_what_used_no_call_only_the_newest_is_shown(policy):
    _lead, run_id = policy.run()
    policy.review(run_id, S2, H1)
    for revision in (H2, H3, H4):
        policy.reviews.skip_review(run_id, S2, revision, "ambiguous_step")
    assert [said["revision"] for said in policy.view(run_id)["summaries"]] == [H4, H1]


def test_a_skip_is_for_one_of_the_wires_reasons(policy):
    _lead, run_id = policy.run()
    with pytest.raises(ValueError):
        policy.reviews.skip_review(run_id, S2, H1, PRIVATE)
    assert "ambiguous_step" in LEAD_REVIEW_SKIP_REASONS


def test_the_state_the_events_and_the_log_hold_no_word_of_the_evidence(policy):
    lead, run_id = policy.run()
    policy.review(run_id, S2, H1)
    with policy.service.runs.db.read() as conn:
        audit = conn.execute("SELECT audit FROM lead_reviews").fetchone()[0]
        kept = [
            tuple(row)
            for name in ("lead_runs", "lead_sessions", "lead_reviews", "lead_events")
            for row in conn.execute(f"SELECT * FROM {name}")
        ]
    assert PRIVATE in json.dumps(policy.reviewer.store.detail(audit).report), "the report has it, on its own route"
    served = json.dumps(
        [policy.service.state_view(), ok(policy.service.handle("status", {}, lead)), policy.service.hook_prompt(lead)]
    )
    words = [
        PRIVATE,
        *(item["text"] for item in PACKETS["code"]["evidence"]),
        *(task["text"] for task in PACKETS["code"]["tasks"]),
    ]
    for text in (served, repr(kept), "\n".join(policy.log)):
        assert not any(json.dumps(word)[1:-1] in text or word in text for word in words)
