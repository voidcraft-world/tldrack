"""A LEAD run and its plan: the one join, the reconcile, the stored column, and the lead's CLI.

The service is the real one over fakes (`lead_fakes.py`); the CLI talks to `Rack`, which stands in for
the bridge and holds the run as `/lead/state` would serve it.
"""

from __future__ import annotations

import copy
import json
import sqlite3
from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from lead_fakes import H1, build, launch_and_start, ok, publish, worker_appears
from test_plan_cli import linked_tree
from test_plan_page import drawn
from tldrack import mission_cli, plan_cli, plan_doc, plan_page, rack_db
from tldrack.lead import cli as lead_cli
from tldrack.lead import plan_link
from tldrack.lead.runs import LeadError
from tldrack.plans import PlanStore

VECTORS = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/plan-vectors.json").read_text(encoding="utf-8")
)


def base() -> dict:
    return copy.deepcopy(VECTORS["base"])


def run_step(step_id: str, title: str, state: str = "pending", **more: object) -> dict:
    return {
        "step_id": step_id,
        "title": title,
        "state": state,
        "kind": "change",
        "worker_session": None,
        "pr_url": None,
        "branch": None,
        "merge_proof": None,
        **more,
    }


def merged(number: int) -> dict:
    """A change step's fields once its PR is verified merged, as `/lead/state` serves them (lead/close.py § MERGE EVIDENCE)."""
    url = f"https://github.com/o/r/pull/{number}"
    return {"pr_url": url, "merge_proof": {"pr": number, "url": url, "head": "a" * 40, "by": "lead merge"}}


# ── the one join ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "step, expected",
    [
        (run_step("S1", "anything", plan_step="2.1"), "2.1"),
        (run_step("S1", "2.1 Move parsing to a worker"), "2.1"),
        (run_step("S1", "2.1 · Move parsing"), "2.1"),
        (run_step("S1", "2.1: Move parsing"), "2.1"),
        (run_step("S1", "2.1. Move parsing"), "2.1"),
        (run_step("S1", "  1.2 — A budget"), "1.2"),
        (run_step("S1", "2.1"), "2.1"),
        (run_step("S1", "2.10 Something else"), None),
        (run_step("S1", "Move parsing (2.1)"), None),
        (run_step("S1", "9.9 Not in the plan"), None),
        (run_step("S1", "2.1 Move parsing", plan_step="9.9"), "2.1"),
        (run_step("S1", ""), None),
    ],
)
def test_a_run_step_names_its_plan_step_or_its_title_opens_with_it(step, expected):
    assert plan_link.plan_step_of(step, base()) == expected


def test_lead_state_gains_the_plan_key_and_each_steps_plan_step():
    state = {
        "runs": [
            {"id": "R1", "plan_path": "/a/plan.html", "steps": [run_step("S1", "2.1 Move parsing"), run_step("S2", "Tidy up")]},
            {"id": "R2", "plan_path": "/tmp/prose.md", "steps": [run_step("S1", "2.1 Looks like one")]},
        ]
    }
    found = {"key": "0123456789abcdef", "plan": base()}
    out = plan_link.annotate(state, lambda path: found if path == "/a/plan.html" else None)
    assert out["runs"][0]["plan_key"] == "0123456789abcdef"
    assert [step["plan_step"] for step in out["runs"][0]["steps"]] == ["2.1", None]
    assert out["runs"][1]["plan_key"] is None and out["runs"][1]["steps"][0]["plan_step"] is None


# ── the reconcile ───────────────────────────────────────────────────────────

NOW, TODAY = "2026-11-28T10:00:00Z", "2026-11-28"


def test_a_worker_on_a_step_claims_it_and_a_close_ticks_it_with_the_pr():
    plan = base()
    steps = [run_step("S3", "2.1 Move parsing", "working", worker_session="wt-r1-s3")]
    assert plan_link.reconcile(plan, steps, now=NOW, today=TODAY) == ["plan: 2.1 doing · wt-r1-s3"]
    assert plan_doc.step_of(plan, "2.1")["claim"] == {"by": "wt-r1-s3", "at": NOW}
    assert plan_link.reconcile(plan, steps, now=NOW, today=TODAY) == []

    steps = [run_step("S3", "2.1 Move parsing", "closed", worker_session="wt-r1-s3", **merged(7))]
    assert plan_link.reconcile(plan, steps, now=NOW, today=TODAY) == ["plan: 2.1 done · https://github.com/o/r/pull/7"]
    assert plan_doc.step_of(plan, "2.1")["done"] == {"at": TODAY, "note": "https://github.com/o/r/pull/7"}
    assert plan_link.reconcile(plan, steps, now=NOW, today=TODAY) == [] and plan_doc.validate(plan) == []


def test_a_closed_report_is_proved_by_its_branch_and_a_new_worker_takes_the_claim_over():
    plan = base()
    steps = [
        run_step("S2", "1.2 A budget", "working", worker_session="wt-new"),
        run_step("S3", "2.1 Move parsing", "closed", kind="report", branch="lead/r1-s3"),
    ]
    assert plan_link.reconcile(plan, steps, now=NOW, today=TODAY) == ["plan: 1.2 doing · wt-new", "plan: 2.1 done · lead/r1-s3"]
    assert plan_doc.step_of(plan, "1.2")["claim"]["by"] == "wt-new"


def test_a_closed_step_whose_plan_step_still_waits_is_left_and_said_then_heals():
    plan = base()
    plan_doc.step_of(plan, "2.2").pop("gate")
    late = [run_step("S4", "2.2 Pick the default", "closed", **merged(9))]
    (line,) = plan_link.reconcile(plan, late, now=NOW, today=TODAY)
    assert line.startswith("plan: 2.2 not ticked (2.2 follows 1.2, 2.1")
    assert plan_doc.step_of(plan, "2.2")["state"] == "todo" and plan_doc.validate(plan) == []
    every = [
        run_step("S2", "1.2 A budget", "closed", **merged(2)),
        run_step("S3", "2.1 Move parsing", "closed", **merged(3)),
        *late,
    ]
    assert len(plan_link.reconcile(plan, every, now=NOW, today=TODAY)) == 3
    assert plan_doc.progress(plan)["done"] == 4


def test_an_abandoned_step_gives_back_only_its_own_workers_claim():
    plan = base()
    plan_link.reconcile(plan, [run_step("S3", "2.1 Move parsing", "working", worker_session="wt-r1-s3")], now=NOW, today=TODAY)
    gone = [run_step("S3", "2.1 Move parsing", "abandoned", worker_session="wt-r1-s3")]
    assert plan_link.reconcile(plan, gone, now=NOW, today=TODAY) == ["plan: 2.1 back to todo (S3 was abandoned)"]
    assert plan_doc.step_of(plan, "2.1")["state"] == "todo"
    # 1.2 is held by someone this run did not start: an abandoned step with another worker leaves it.
    assert (
        plan_link.reconcile(plan, [run_step("S2", "1.2 A budget", "abandoned", worker_session="wt-x")], now=NOW, today=TODAY)
        == []
    )
    assert plan_doc.step_of(plan, "1.2")["claim"]["by"] == "wt-budget"


def test_pending_failed_and_unlinked_steps_change_nothing():
    plan = base()
    steps = [
        run_step("S1", "2.1 Move parsing", "pending"),
        run_step("S2", "2.1 Move parsing", "failed"),
        run_step("S3", "Tidy", "closed"),
    ]
    assert plan_link.reconcile(plan, steps, now=NOW, today=TODAY) == [] and plan == base()


def test_a_plan_step_a_run_delivers_is_led_until_that_run_step_finishes():
    plan = base()
    steps = [run_step("S3", "2.1 Move parsing", "working"), run_step("S9", "1.2 A budget", "closed", **merged(9))]
    assert plan_link.led_step(steps, plan, "2.1")["step_id"] == "S3"
    assert plan_link.led_step(steps, plan, "1.2") is None and plan_link.led_step(steps, plan, "2.2") is None
    # A change closed before its PR merged is still the run's to tick: never a hand's.
    unmerged = [run_step("S9", "1.2 A budget", "closed", pr_url="https://github.com/o/r/pull/9")]
    assert plan_link.led_step(unmerged, plan, "1.2")["step_id"] == "S9"
    assert plan_link.led_step([run_step("S9", "1.2 A budget", "closed", kind="report")], plan, "1.2") is None


# ── a note added after the step was registered (lead/plan_link.py) ────────────


def test_notes_to_add_are_the_plan_steps_notes_the_stored_brief_lacks():
    plan = base()
    plan_doc.add_note(plan, "2.2", "Before the registration")
    stored = plan_doc.brief_text(plan, "2.2", "/p/plan.html", led=True)
    plan_doc.add_note(plan, "2.2", "After it")
    plan_doc.add_note(plan, "2.2", "And once more")
    step = run_step("S4", "anything", plan_step="2.2")
    assert plan_link.notes_to_add(step, stored, plan) == ["After it", "And once more"]
    assert plan_link.notes_to_add(step, "my own brief", plan) == ["Before the registration", "After it", "And once more"]
    # Line against line: a note that is only part of a line in the brief is still served.
    assert plan_link.notes_to_add(step, "Do it. After it, ship.", plan)[1] == "After it"
    assert plan_link.notes_to_add(run_step("S4", "Tidy"), stored, plan) == []
    assert plan_link.notes_to_add(step, stored, None) == []


def note(text: str, path: Path) -> None:
    assert CliRunner().invoke(plan_cli.plan, ["note", "2.2", text, "--plan", str(path)], catch_exceptions=False).exit_code == 0


def test_a_later_worker_reads_every_note_once_after_the_lead_restarts(tmp_path, monkeypatch):
    """The step's acceptance: three notes from main and a linked worktree, one before the step is registered and
    two after, the lead and the bridge both restarted, then the future worker's brief."""
    main, tree = linked_tree(tmp_path)
    page = plan_page.new_page(base())
    for root in (main, tree):
        (root / "docs").mkdir()
        (root / "docs" / "plan.html").write_text(page, encoding="utf-8")
    plan_path = (main / "docs" / "plan.html").resolve()
    mirror = PlanStore(tmp_path / "plans")

    def bridge(path: str, body: dict | None = None, **_kwargs: object) -> dict:
        assert path == "/plan", path
        mirror.put(body["path"], body["plan"], body["page"])
        return {"ok": True}

    monkeypatch.setattr(plan_cli, "bridge_call", bridge)
    monkeypatch.setattr(plan_cli, "own_session", lambda: None)

    service, fake, _ = build(tmp_path)
    service.bridge.plan_for_path = mirror.plan_for_path
    lead = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    run_id = ok(service.handle("start", {"title": "T", "plan_text": "x", "plan_path": str(plan_path)}, lead))["run"]
    note("Read the budget from 1.2 first", main / "docs" / "plan.html")
    registered = plan_doc.brief_text(on_disk(plan_path), "2.2", str(plan_path), led=True)  # what `--plan-step` sends
    ok(service.handle("step", {"id": "S4", "title": "2.2 · Pick the default", "brief": registered, "plan_step": "2.2"}, lead))
    note("The flag lives in settings.json", tree / "docs" / "plan.html")
    note("Keep the old default for one release", main / "docs" / "plan.html")
    note("The flag lives in settings.json", tree / "docs" / "plan.html")  # a retry says it once

    # The lead dies and a fresh one resumes the run, on a bridge that read its run and its plans back from disk.
    fake.drop(lead)
    service.tick()
    service, fake, _ = build(tmp_path)
    service.bridge.plan_for_path = PlanStore(tmp_path / "plans").plan_for_path
    resumed = ok(service.handle("launch", {"profile": "a", "resume": run_id}, None))["session"]
    ok(service.handle("spawn", {"step": "S4"}, resumed))
    worker = worker_appears(service, fake, resumed, "S4", run_id)
    text = ok(service.handle("brief", {}, worker))["text"]

    for said in ("Read the budget from 1.2 first", "The flag lives in settings.json", "Keep the old default for one release"):
        assert text.count(said) == 1, said
    assert "Notes added to the plan since this step was registered:\n  The flag lives" in text
    # Claims and progress stay as they were: only 2.2's notes moved, and the worktree's copy never did.
    after = on_disk(plan_path)
    expected = base()
    expected["steps"][3]["notes"] = (
        "Read the budget from 1.2 first\nThe flag lives in settings.json\nKeep the old default for one release"
    )
    assert after == expected and plan_doc.progress(after) == plan_doc.progress(base())
    assert (tree / "docs" / "plan.html").read_text(encoding="utf-8") == page


def test_a_bridge_with_no_copy_of_the_plan_serves_the_stored_brief_as_it_was(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=())
    ok(service.handle("step", {"id": "S1", "title": "2.1 Move parsing", "brief": "do it", "plan_step": "2.1"}, lead))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    text = ok(service.handle("brief", {}, worker))["text"]
    assert "\ndo it\n" in text and "Notes added" not in text


# ── a step starts on what the plan says now (lead/plan_link.py) ──────────────


class Planned:
    """A run on the real service whose S1 delivers plan step 2.1, which follows 1.2: a gate nobody has settled."""

    def __init__(self, tmp_path: Path) -> None:
        self.plan = base()
        plan_doc.step_of(self.plan, "2.1")["after"] = ["1.2"]
        plan_doc.step_of(self.plan, "1.2")["gate"] = "operator"
        self.path = str(tmp_path / "plan.html")
        self.mirror = PlanStore(tmp_path / "plans")
        self.service, self.fake, _ = build(tmp_path)
        self.service.bridge.plan_for_path = self.mirror.plan_for_path
        self.push()
        self.lead = ok(self.service.handle("launch", {"profile": "auto"}, None))["session"]
        start = {"title": "T", "plan_text": "x", "plan_path": self.path}
        self.run_id = ok(self.service.handle("start", start, self.lead))["run"]

    def push(self) -> None:
        self.mirror.put(self.path, self.plan, plan_page.new_page(self.plan))

    def add(self, step_id: str = "S1", plan_step: str = "2.1", **more: object) -> None:
        body = {
            "id": step_id,
            "title": "t",
            "brief": plan_link.led_brief(self.plan, plan_step, self.path),
            "plan_step": plan_step,
        }
        ok(self.service.handle("step", {**body, **more}, self.lead))

    def spawn(self, step_id: str = "S1", **more: object) -> tuple[int, dict]:
        """`lead spawn` as its CLI sends it once the plan is pushed."""
        return self.service.handle("spawn", {"step": step_id, "plan_current": True, **more}, self.lead)

    def brief(self, step_id: str = "S1") -> str:
        worker = worker_appears(self.service, self.fake, self.lead, step_id, self.run_id)
        return ok(self.service.handle("brief", {}, worker))["text"]


@pytest.fixture
def planned(tmp_path) -> Planned:
    return Planned(tmp_path)


def test_a_step_behind_a_waived_gate_starts_only_once_its_brief_says_so(planned):
    planned.add()
    status, body = planned.spawn()
    assert status == 409 and '`tldrack plan note 2.1 "1.2: <why 2.1 may start now>"`' in body["error"]
    assert planned.service.runs.step(planned.run_id, "S1")["state"] == "pending"

    plan_doc.add_note(planned.plan, "2.1", "Read the budget from 1.2 first")  # names it, but says nothing of the wait
    planned.push()
    assert planned.spawn()[0] == 409
    plan_doc.add_note(planned.plan, "2.1", "1.2: the operator waived it")
    planned.push()
    ok(planned.spawn())
    assert planned.brief().count("1.2: the operator waived it") == 1


def test_a_worker_reads_the_plan_as_it_was_corrected_after_its_step_was_registered(planned):
    plan_doc.step_of(planned.plan, "2.1")["change"] = "The pin has moved already."
    planned.add()
    plan_doc.mark_done(planned.plan, "1.2", "PR #2", TODAY)
    plan_doc.step_of(planned.plan, "2.1")["change"] = "The pin did not move: move it here first."
    planned.push()
    ok(planned.spawn())
    text = planned.brief()
    assert "Change: The pin did not move: move it here first." in text and "After: 1.2 (done)" in text
    assert "The pin has moved already." not in text and "Notes added" not in text


def test_a_brief_the_lead_wrote_is_neither_replaced_nor_asked_about(planned):
    planned.add(brief="my own brief")
    ok(planned.spawn())
    assert "\nmy own brief\n" in planned.brief()


def test_a_plan_that_was_not_pushed_changes_nothing_at_the_spawn(planned):
    planned.add()
    stored = planned.service.runs.step(planned.run_id, "S1")["brief"]
    plan_doc.step_of(planned.plan, "2.1")["change"] = "Something newer."
    planned.push()
    ok(planned.service.handle("spawn", {"step": "S1"}, planned.lead))
    assert planned.service.runs.step(planned.run_id, "S1")["brief"] == stored


def test_a_refused_spawn_keeps_the_stored_brief(planned):
    planned.add()
    before = planned.service.runs.step(planned.run_id, "S1")["brief"]
    with pytest.raises(LeadError, match="pending now"):
        planned.service.runs.note_spawn(
            planned.run_id, "S1", expect=("failed",), branch="b", session="s", profile="a", follow_up=False, brief="new"
        )
    assert planned.service.runs.step(planned.run_id, "S1")["brief"] == before


def test_only_what_the_runs_own_order_does_not_hold_needs_a_note():
    plan = base()
    plan_doc.step_of(plan, "2.2").pop("gate")  # it follows 1.2 and 2.1, both unfinished
    s1 = run_step("S1", "x", plan_step="1.2", after=[])
    s2 = run_step("S2", "x", plan_step="2.1", after=[])
    s3 = run_step("S3", "x", plan_step="2.2", after=["S1", "S2"], brief=plan_link.led_brief(plan, "2.2", "/p/plan.html"))
    assert plan_link.unexplained(s3, [s1, s2, s3], plan) == []
    assert plan_link.unexplained({**s3, "after": ["S1"]}, [s1, s2, s3], plan) == ["2.1"]
    # An operator gate can have its work merged and its verdict open, so the run's order does not speak for it.
    plan_doc.step_of(plan, "2.1")["gate"] = "operator"
    assert plan_link.unexplained(s3, [s1, s2, s3], plan) == ["2.1"]
    plan_doc.drop(plan, "2.2", "not wanted")
    assert plan_link.unexplained(s3, [s1, s2, s3], plan) == [], "a dropped step takes no note"


def test_a_tell_to_a_starting_worker_says_that_it_comes_late_and_what_does_not(planned):
    planned.add(brief="my own brief")
    ok(planned.spawn())
    told = ok(planned.service.handle("tell", {"step": "S1", "text": "The pin did not move."}, planned.lead))
    assert "first turn ends" in told["late"] and "tldrack plan note 2.1" in told["late"]
    assert f"tldrack lead drop {told['id']}" in told["late"]
    plan_doc.add_note(planned.plan, "2.1", "The pin did not move.")
    planned.push()
    assert "The pin did not move." in planned.brief(), "the way it names is still in time"
    again = ok(planned.service.handle("tell", {"step": "S1", "text": "One more."}, planned.lead))
    assert "late" not in again


# ── a change ticks only on its verified merge (lead/close.py § MERGE EVIDENCE) ──


def linked(tmp_path, *, kind="change", merge="auto"):
    """A run whose one step S1 delivers plan step 2.1, with its worker live; GitHub holds its open PR."""
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=())
    ok(service.handle("merge-mode", {"lead": lead, "merge": merge}, None))
    ok(service.handle("step", {"id": "S1", "title": "Move parsing", "brief": "b", "plan_step": "2.1", "kind": kind}, lead))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    branch = service.runs.step(run_id, "S1")["branch"]
    fake.gh.open_pr(branch)
    return service, fake, clock, lead, run_id, worker, branch


def tick_plan(service, plan) -> list[str]:
    """What the lead's CLI does after a verb: reconcile the plan against `/lead/state`."""
    (run,) = service.state_view()["runs"]
    return plan_link.reconcile(plan, run["steps"], now=NOW, today=TODAY)


def test_a_close_on_an_open_pr_ticks_nothing_until_the_bridge_sees_it_merge(tmp_path):
    service, fake, clock, lead, run_id, worker, branch = linked(tmp_path)
    publish(fake, branch)
    service.tick()
    plan = base()
    assert tick_plan(service, plan) == ["plan: 2.1 doing · " + worker]
    ok(service.handle("close", {"step": "S1", "open_pr": True}, lead))
    assert tick_plan(service, plan) == ["plan: 2.1 not ticked (S1 is closed; its PR is not verified merged yet)"]
    assert plan_doc.step_of(plan, "2.1")["state"] == "doing"
    assert plan_link.led_step(service.runs.steps(run_id), plan, "2.1")["step_id"] == "S1", "no hand ticks it either"

    # The operator merges it on GitHub; the task group's poll sees it, and the watcher verifies it.
    fake.gh.pr["state"] = "MERGED"
    fake.worktree.worker(branch).update(pr_state="merged")
    service.tick()
    step = service.runs.step(run_id, "S1")
    assert step["merged"]["by"] == "after close" and step["merged"]["head"] == H1
    assert any(e["kind"] == "merged" and e["detail"].get("after_close") for e in service.runs.history(run_id))
    assert tick_plan(service, plan) == ["plan: 2.1 done · https://github.com/o/r/pull/7"]
    assert plan_link.led_step(service.runs.steps(run_id), plan, "2.1") is None


def test_a_closed_pr_that_never_merges_never_ticks(tmp_path):
    service, fake, clock, lead, run_id, worker, branch = linked(tmp_path, merge="manual")
    publish(fake, branch)
    service.tick()
    ok(service.handle("close", {"step": "S1"}, lead))
    fake.gh.pr["state"] = "CLOSED"
    fake.worktree.worker(branch).update(pr_state="closed")
    for _ in range(3):
        clock.now += 3600
        service.tick()
    plan = base()
    tick_plan(service, plan)
    assert plan_doc.step_of(plan, "2.1")["state"] != "done" and service.runs.step(run_id, "S1")["merged"] is None


def test_lead_status_verifies_a_merge_the_watcher_has_not_seen_yet(tmp_path):
    service, fake, clock, lead, run_id, worker, branch = linked(tmp_path, merge="manual")
    publish(fake, branch)
    service.tick()
    ok(service.handle("close", {"step": "S1"}, lead))
    fake.gh.pr["state"] = "MERGED"
    fake.worktree.worker(branch).update(pr_state="merged")
    ok(service.handle("status", {}, lead))  # the CLI reconciles right after this
    assert service.runs.step(run_id, "S1")["merged"]["by"] == "after close"


def test_github_is_asked_once_per_merge_the_task_group_reports_not_every_tick(tmp_path):
    service, fake, clock, lead, run_id, worker, branch = linked(tmp_path, merge="manual")
    publish(fake, branch)
    service.tick()
    ok(service.handle("close", {"step": "S1"}, lead))
    views = lambda: sum(1 for argv in fake.gh.calls if argv[1:3] == ["pr", "view"])  # noqa: E731
    service.tick()
    assert views() == 1, "asked once after the close"
    for _ in range(5):
        clock.now += 3600
        service.tick()
    assert views() == 1, "the task group's record still says open: it says when to ask again"
    fake.worktree.worker(branch).update(pr_state="merged")  # GitHub still says OPEN (its API lags)
    service.tick()
    service.tick()
    assert views() == 2, "asked at once on the record's merge, then not again within the retry"
    clock.now += 301
    fake.gh.pr["state"] = "MERGED"
    service.tick()
    assert views() == 3 and service.runs.step(run_id, "S1")["merged"] is not None
    service.tick()
    assert views() == 3, "proved: never asked again"


def test_a_historical_closed_record_with_no_proof_waits_for_github_after_a_restart(tmp_path):
    service, fake, clock, lead, run_id, worker, branch = linked(tmp_path, merge="manual")
    # A close from before the rule: a claim, no merge verdict, no `merged` record.
    record = {"claim": H1, "killed": True, "at": clock.now, "kind": "change", "delivered": "ready"}
    service.runs.update_step(run_id, "S1", state="closed", close_facts=record)
    fake.drop(worker)
    fake.worktree.group["workers"].clear()  # its worktree was cleaned: no record, and no PR url to ask about
    plan = base()
    assert tick_plan(service, plan) == ["plan: 2.1 not ticked (S1 is closed; its PR is not verified merged yet)"]
    service.tick()
    assert fake.gh.calls == [], "nothing names its PR"
    # A record that names the PR (a later close wrote it): asked on the first tick after the restart, then on retry.
    service.runs.update_step(run_id, "S1", close_facts={**record, "pr": "https://github.com/o/r/pull/7"})
    service.tick()
    assert len(fake.gh.calls) == 1 and service.runs.step(run_id, "S1")["merged"] is None
    fake.gh.pr["state"] = "MERGED"
    service.tick()
    assert len(fake.gh.calls) == 1, "within the retry"
    clock.now += 301
    service.tick()
    assert service.runs.step(run_id, "S1")["merged"]["head"] == H1
    assert tick_plan(service, plan) == ["plan: 2.1 done · https://github.com/o/r/pull/7"]


def test_a_historical_by_hand_close_keeps_its_proof(tmp_path):
    service, fake, clock, lead, run_id, worker, branch = linked(tmp_path, merge="manual")
    record = {"claim": None, "killed": True, "at": clock.now, "kind": "change", "delivered": "by hand", "merged_head": H1}
    service.runs.update_step(run_id, "S1", state="closed", close_facts=record)
    fake.worktree.worker(branch).update(pr_url="https://github.com/o/r/pull/7")
    plan = base()
    assert tick_plan(service, plan) == ["plan: 2.1 done · https://github.com/o/r/pull/7"]


def test_a_report_ticks_on_its_saved_report_whatever_the_merge_setting(tmp_path):
    service, fake, clock, lead, run_id, worker, branch = linked(tmp_path, kind="report")
    service.runs.save_report(run_id, "S1", "what I found", tmp_path / "reports")
    ok(service.handle("close", {"step": "S1"}, lead))
    plan = base()
    assert tick_plan(service, plan)[-1].startswith("plan: 2.1 done · ")
    assert fake.gh.calls == [], "a report has no PR to ask about"


# ── the stored column ───────────────────────────────────────────────────────


def test_a_step_keeps_its_plan_step_and_lead_state_serves_it(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=())
    ok(service.handle("step", {"id": "S1", "title": "A load timeline", "brief": "do it", "plan_step": "24.2"}, lead))
    ok(service.handle("step", {"id": "S2", "title": "24.3 A budget", "brief": "do it"}, lead))
    assert [step["plan_step"] for step in service.runs.steps(run_id)] == ["24.2", None]
    (run,) = service.state_view()["runs"]
    assert [step["plan_step"] for step in run["steps"]] == ["24.2", None]
    status, body = service.handle("step", {"id": "S3", "title": "t", "brief": "b", "plan_step": "not an id"}, lead)
    assert status == 400 and "a plan step is an id" in body["error"]


def test_a_rack_db_from_before_the_column_gains_it_and_keeps_its_steps(tmp_path):
    path = tmp_path / "rack.sqlite"
    conn = sqlite3.connect(path, isolation_level=None)
    for script in rack_db.MIGRATIONS[:5]:
        conn.executescript(script)
    conn.execute("PRAGMA user_version = 5")
    conn.execute(
        "INSERT INTO lead_runs (id, title, lead_identity, parallel_max, spawn_cap, state, created_at) VALUES ('R0001-abcd', 't', 'x', 2, 4, 'open', 0)"
    )
    conn.execute(
        "INSERT INTO lead_steps (run_id, step_id, ord, title, brief, kind, lane, after, state)"
        " VALUES ('R0001-abcd', 'S1', 1, '24.2 A load timeline', 'b', 'change', 'claude', '[]', 'working')"
    )
    conn.close()
    with rack_db.RackDb(path).read() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == rack_db.SCHEMA_VERSION
        assert [tuple(row) for row in conn.execute("SELECT step_id, title, plan_step FROM lead_steps")] == [
            ("S1", "24.2 A load timeline", None)
        ]


# ── the lead's CLI ──────────────────────────────────────────────────────────


class Rack:
    """The bridge as the lead's CLI sees it: the run as `/lead/state` serves it, and the plan routes."""

    def __init__(self, plan_path: Path | None) -> None:
        self.plan_path = plan_path
        self.steps: list[dict] = []
        self.calls: list[tuple[str, dict | None]] = []

    def __call__(self, path: str, body: dict | None = None, **_kwargs: object) -> dict:
        self.calls.append((path, body))
        if path == "/lead/state":
            plan = plan_doc.read_island(self.plan_path.read_text(encoding="utf-8")) if self.plan_path else None
            steps = [{**step, "plan_step": plan_link.plan_step_of(step, plan) if plan else None} for step in self.steps]
            return {"runs": [{"id": "R1", "lead_session": "lead-one", "state": "open", "steps": steps}]}
        if path == "/plan/led":
            step = plan_link.led_step(self.steps, on_disk(self.plan_path), body["step"])
            return {"led": bool(step), "run": "R1", "run_step": step and step["step_id"]}
        if path == "/plan/mine":
            return {"path": str(self.plan_path) if self.plan_path else None}
        if path == "/lead/whoami":
            return {"ok": True, "run": "R1", "title": "T", "session": "lead-one"}
        if path == "/lead/step":
            return {"ok": True, "run": "R1", "added": [body["id"]]}
        return {"ok": True, "text": f"{path} ok"}

    def sent(self, path: str) -> list[dict]:
        return [body for called, body in self.calls if called == path and body is not None]


@pytest.fixture
def plan_path(tmp_path) -> Path:
    path = tmp_path / "plan.html"
    path.write_text(plan_page.new_page(base()), encoding="utf-8")
    return path


@pytest.fixture
def rack(plan_path, monkeypatch) -> Rack:
    stand_in = Rack(plan_path)
    for module in (lead_cli, plan_cli):
        monkeypatch.setattr(module, "bridge_call", stand_in)
    monkeypatch.setattr(lead_cli, "require_session", lambda: "lead-one")
    monkeypatch.setattr(lead_cli, "own_session", lambda: "lead-one")
    monkeypatch.setattr(plan_cli, "own_session", lambda: "lead-one")
    monkeypatch.setattr(mission_cli, "own_session", lambda: "lead-one")
    return stand_in


def lead(*args: object):
    return CliRunner().invoke(lead_cli.lead, [str(arg) for arg in args], catch_exceptions=False)


def on_disk(path: Path) -> dict:
    return plan_doc.read_island(path.read_text(encoding="utf-8"))


def test_start_on_a_tldrack_plan_checks_it_pushes_it_and_sends_its_data(plan_path, rack):
    assert lead("start", "--plan", plan_path, "--title", "Wave 2").exit_code == 0
    (push,) = rack.sent("/plan")
    assert push["path"] == str(plan_path) and push["plan"] == on_disk(plan_path)
    (start,) = rack.sent("/lead/start")
    assert start["plan_path"] == str(plan_path) and json.loads(start["plan_text"])["format"] == plan_doc.FORMAT


def with_run(plan_path, **run) -> None:
    plan = {**on_disk(plan_path), "run": run}
    plan_path.write_text(plan_doc.write_island(plan_path.read_text(encoding="utf-8"), plan), encoding="utf-8")


def test_a_run_starts_on_the_base_and_the_cap_its_plan_says(plan_path, rack):
    with_run(plan_path, base="feat/new-inbox", parallel=2)
    assert lead("start", "--plan", plan_path, "--title", "T").exit_code == 0
    (sent,) = rack.sent("/lead/start")
    assert (sent["base"], sent["parallel"]) == ("feat/new-inbox", 2)


def test_a_flag_wins_over_the_plan_and_says_so(plan_path, rack):
    with_run(plan_path, base="feat/new-inbox", parallel=2)
    said = lead("start", "--plan", plan_path, "--title", "T", "--base", "main", "--parallel", "2").output
    (sent,) = rack.sent("/lead/start")
    assert (sent["base"], sent["parallel"]) == ("main", 2)
    assert "it says base feat/new-inbox; your --base main wins" in said and "--parallel" not in said


@pytest.mark.parametrize("plan_base", [None, "feat/new-inbox"])
def test_start_refuses_an_explicitly_empty_base(plan_path, rack, tmp_path, monkeypatch, plan_base):
    if plan_base is not None:
        with_run(plan_path, base=plan_base)
    service, _, _ = build(tmp_path)
    session = ok(service.handle("launch", {"profile": "auto"}, None))["session"]

    def post(verb, body):
        status, answer = service.handle(verb, body, session)
        if status >= 400:
            raise mission_cli.BridgeRefused(answer["error"], status, answer)
        return answer

    monkeypatch.setattr(lead_cli, "post", post)
    result = lead("start", "--plan", plan_path, "--title", "T", "--base", "")
    assert result.exit_code == 1 and "--base must be a branch name on origin" in result.output


def test_a_plan_that_says_neither_starts_as_before(plan_path, rack):
    assert lead("start", "--plan", plan_path, "--title", "T").exit_code == 0
    (sent,) = rack.sent("/lead/start")
    assert sent["base"] == "main" and "parallel" not in sent


def test_start_refuses_a_tldrack_plan_the_checker_refuses(plan_path, rack):
    plan = on_disk(plan_path)
    plan["steps"][2]["after"] = ["9.9"]
    plan_path.write_text(plan_doc.write_island(plan_path.read_text(encoding="utf-8"), plan), encoding="utf-8")
    result = lead("start", "--plan", plan_path, "--title", "Wave 2")
    assert result.exit_code == 1 and "tldrack plan check" in result.output and 'unknown step "9.9"' in result.output
    assert rack.sent("/lead/start") == []


def test_start_on_any_other_document_is_what_it_always_was(tmp_path, rack):
    prose = tmp_path / "plan.md"
    prose.write_text("# Do the thing\n", encoding="utf-8")
    assert lead("start", "--plan", prose, "--title", "T").exit_code == 0
    assert rack.sent("/plan") == []
    assert rack.sent("/lead/start")[0] == {
        "session": "lead-one", "binds": True, "plan_text": "# Do the thing\n", "plan_path": str(prose.resolve()), "title": "T",
        "base": "main",
    }  # fmt: skip


def test_a_step_from_a_plan_step_takes_its_title_brief_and_after(plan_path, rack):
    rack.steps = [run_step("S2", "1.2 · A budget per stage", "working")]
    assert lead("step", "add", "S4", "--plan-step", "2.2").exit_code == 1  # 2.1 is not done and not in the run
    rack.steps.append(run_step("S3", "2.1 · Move parsing to a worker", "pending"))
    assert lead("step", "add", "S4", "--plan-step", "2.2").exit_code == 0
    (sent,) = rack.sent("/lead/step")
    assert sent["title"] == "2.2 · Pick the default" and sent["plan_step"] == "2.2" and sent["after"] == ["S2", "S3"]
    assert sent["brief"].startswith("# Step 2.2 · Pick the default") and "## Rules for every step" in sent["brief"]
    assert "finish with `tldrack lead ready`" in sent["brief"] and "tldrack plan done" not in sent["brief"]


def test_a_done_dependency_needs_no_run_step_and_what_is_given_wins(plan_path, rack, tmp_path):
    own = tmp_path / "brief.md"
    own.write_text("my own brief", encoding="utf-8")
    assert lead("step", "add", "S3", "--plan-step", "2.1", "--title", "Mine", "--brief-file", own).exit_code == 0
    (sent,) = rack.sent("/lead/step")
    assert (sent["title"], sent["brief"], sent["after"], sent["plan_step"]) == ("Mine", "my own brief", [], "2.1")


def test_a_step_with_no_plan_step_still_needs_its_title_and_brief(rack, tmp_path):
    assert lead("step", "add", "S1").exit_code == 2
    own = tmp_path / "brief.md"
    own.write_text("b", encoding="utf-8")
    assert lead("step", "add", "S1", "--title", "T", "--brief-file", own).exit_code == 0
    assert "plan_step" not in rack.sent("/lead/step")[0]


def test_a_brief_too_long_for_a_step_points_at_the_rules_instead(plan_path, rack):
    plan = on_disk(plan_path)
    plan["rules"] = "r" * 11_900
    plan_path.write_text(plan_doc.write_island(plan_path.read_text(encoding="utf-8"), plan), encoding="utf-8")
    assert lead("step", "add", "S3", "--plan-step", "2.1").exit_code == 0
    brief = rack.sent("/lead/step")[0]["brief"]
    assert len(brief) < 12_000 and "rrrr" not in brief and f"tldrack plan brief 2.1 --plan {plan_path}" in brief


def test_spawn_close_and_status_keep_the_plan_in_step_with_the_run(plan_path, rack):
    rack.steps = [run_step("S3", "2.1 · Move parsing", "spawning", worker_session="wt-r1-s3")]
    spawned = lead("spawn", "S3")
    assert spawned.exit_code == 0 and "plan: 2.1 doing · wt-r1-s3" in spawned.output
    assert on_disk(plan_path)["steps"][2]["state"] == "doing"
    rack.steps[0].update(state="closed", **merged(7))
    closed = lead("close", "S3")
    assert "plan: 2.1 done · https://github.com/o/r/pull/7" in closed.output
    assert on_disk(plan_path)["steps"][2]["done"]["note"] == "https://github.com/o/r/pull/7"
    # The spawn pushes the plan as it stands first (its brief reads later notes from the bridge's copy), then the tick.
    assert [push["plan"]["steps"][2]["state"] for push in rack.sent("/plan")] == ["todo", "doing", "done"]
    assert rack.sent("/lead/spawn")[0]["plan_current"] is True
    before = plan_path.read_bytes()
    quiet = lead("status")
    assert "plan:" not in quiet.output and plan_path.read_bytes() == before and len(rack.sent("/plan")) == 3


def test_a_spawn_whose_plan_the_rack_did_not_get_does_not_say_it_is_current(plan_path, rack, monkeypatch):
    def deaf(path: str, body: dict | None = None, **_kwargs: object) -> dict:
        if path == "/plan":
            raise click.ClickException("down")
        return rack(path, body)

    monkeypatch.setattr(plan_cli, "bridge_call", deaf)
    rack.steps = [run_step("S3", "2.1 · Move parsing", "spawning", worker_session="wt-r1-s3")]
    assert lead("spawn", "S3").exit_code == 0 and "plan_current" not in rack.sent("/lead/spawn")[0]


def test_a_tick_the_cli_missed_heals_on_the_next_status(plan_path, rack):
    rack.steps = [run_step("S3", "2.1 · Move parsing", "closed", **merged(7))]
    assert "plan: 2.1 done" in lead("status").output and on_disk(plan_path)["steps"][2]["state"] == "done"


def test_a_run_with_no_tldrack_plan_reconciles_nothing_and_says_nothing(rack):
    rack.plan_path = None
    rack.steps = [run_step("S3", "2.1 · Move parsing", "closed")]
    result = lead("status")
    assert result.exit_code == 0 and "plan" not in result.output and rack.sent("/plan") == []


def test_a_bridge_without_the_plan_routes_never_breaks_a_lead_verb(plan_path, rack, monkeypatch):
    def older(path: str, body: dict | None = None, **_kwargs: object) -> dict:
        if path.startswith("/plan"):
            raise click.ClickException(plan_cli.MISSING)
        return rack(path, body)

    monkeypatch.setattr(lead_cli, "bridge_call", older)
    result = lead("status")
    assert result.exit_code == 0 and result.output.strip() == "/lead/status ok"


# ── operator gates ──────────────────────────────────────────────────────────


def gated_plan() -> dict:
    plan = base()
    plan_doc.mark_done(plan, "1.2", "PR #2", TODAY)
    plan_doc.step_of(plan, "2.1")["gate"] = "operator"
    plan_doc.step_of(plan, "2.2").pop("gate")
    return plan


@pytest.mark.parametrize("kind, proof", [("change", "https://github.com/o/r/pull/7"), ("report", "lead/r1-s3")])
def test_only_the_operators_verdict_releases_a_gate(plan_path, rack, kind, proof):
    plan = gated_plan()
    plan_doc.add_note(plan, "2.1", "Keep the measurements.")
    plan_path.write_text(plan_page.new_page(plan), encoding="utf-8")
    step = run_step("S3", "2.1 Move parsing", "working", kind=kind, branch="lead/r1-s3", worker_session="wt-parser")
    rack.steps = [step]
    assert lead("spawn", "S3").exit_code == 0

    def verdict():
        return CliRunner().invoke(
            plan_cli.plan, ["done", "2.1", "Use the worker", "--plan", str(plan_path)], catch_exceptions=False
        )

    refused = verdict()
    assert refused.exit_code == 1 and "step S3 of LEAD run R1" in refused.output
    step["state"] = "closed"
    if kind == "change":
        assert "step S3 of LEAD run R1" in verdict().output
        step.update(merged(7))
    closed = lead("close", "S3")
    after = on_disk(plan_path)
    gate = plan_doc.step_of(after, "2.1")
    assert gate["state"] == "todo" and "claim" not in gate and "done" not in gate
    assert gate["notes"].startswith("Keep the measurements.") and gate["notes"].count(proof) == 1
    assert closed.exit_code == 0
    assert [line for line in closed.output.splitlines() if line.startswith("plan:")] == [
        f"plan: 2.1 work is in · {proof} · awaiting the operator's verdict"
    ]
    assert plan_doc.view(after)["status"]["2.2"] == "waiting"
    assert plan_doc.next_text(after, "plan.html").startswith("WITH THE OPERATOR · 2.1")
    assert "with the operator" in plan_doc.status_text(after)
    assert proof in plan_doc.brief_text(after, "2.1", "plan.html")
    assert "plan:" not in lead("status").output and on_disk(plan_path) == after
    assert verdict().exit_code == 0
    settled = on_disk(plan_path)
    assert plan_doc.step_of(settled, "2.1")["done"]["note"] == "Use the worker"
    assert plan_doc.view(settled)["status"]["2.2"] == "ready"
    assert "plan:" not in lead("status").output and on_disk(plan_path) == settled
    assert CliRunner().invoke(plan_cli.plan, ["reopen", "2.1", "--plan", str(plan_path)]).exit_code == 0
    for args in [("status",), ("spawn", "S4"), ("close", "S4"), ("abandon", "S5", "--reason", "unused"), ("status",)]:
        result = lead(*args)
        assert result.exit_code == 0 and "plan:" not in result.output
        assert on_disk(plan_path) == after


def test_next_leaves_the_operator_gate_to_the_operator_without_spending_a_worker_slot(tmp_path):
    service, fake, _ = build(tmp_path)
    plan = gated_plan()
    path = str(tmp_path / "plan.html")
    mirror = PlanStore(tmp_path / "plans")
    mirror.put(path, plan)
    service.bridge.plan_for_path = mirror.plan_for_path
    lead = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    run_id = ok(service.handle("start", {"title": "T", "plan_text": "x", "plan_path": path, "parallel": 1}, lead))["run"]
    ok(service.handle("step", {"id": "S1", "title": "Evidence", "brief": "measure", "plan_step": "2.1", "kind": "report"}, lead))
    ok(service.handle("step", {"id": "S2", "title": "Tidy", "brief": "tidy"}, lead))
    status = ok(service.handle("status", {}, lead))
    assert "S1 is with the operator" in status["text"] and "spawn S1" not in status["text"]
    assert [(a["verb"], a["step"]) for a in status["next"]] == [("hold", "S1"), ("spawn", "S2")]
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker_appears(service, fake, lead, "S1", run_id)
    service.runs.save_report(run_id, "S1", "measurements", tmp_path / "reports")
    ok(service.handle("close", {"step": "S1"}, lead))
    ok(service.handle("step", {"id": "S3", "title": "2.2 Pick the default", "brief": "choose", "after": ["S1"]}, lead))
    assert "S3 waits for the operator's verdict on 2.1" in ok(service.handle("status", {}, lead))["text"]
    plan_doc.mark_done(plan, "2.1", "Proceed", TODAY)
    mirror.put(path, plan)
    ok(service.handle("abandon", {"step": "S2", "reason": "unused"}, lead))
    assert "spawn S3" in ok(service.handle("status", {}, lead))["text"]


def test_reopen_repairs_a_gate_ticked_by_an_earlier_merge(plan_path, rack, tmp_path):
    plan = gated_plan()
    proof = merged(7)
    plan_doc.mark_done(plan, "2.1", proof["pr_url"], TODAY)
    plan_path.write_text(plan_page.new_page(plan), encoding="utf-8")
    rack.steps = [run_step("S3", "2.1 Move parsing", "closed", **proof)]
    assert "plan:" not in lead("status").output and on_disk(plan_path) == plan

    assert CliRunner().invoke(plan_cli.plan, ["reopen", "2.1", "--plan", str(plan_path)]).exit_code == 0
    assert "awaiting the operator" in lead("status").output
    before = plan_path.read_bytes()
    assert "plan:" not in lead("status").output and plan_path.read_bytes() == before
    (tmp_path / "page").mkdir()
    page = drawn(tmp_path / "page", rack.sent("/plan")[-1]["page"])
    gate = page["cards"][2]["text"]
    assert "with the operator" in gate and proof["pr_url"] in gate
    assert page["chart"][3]["status"] == "waiting"
