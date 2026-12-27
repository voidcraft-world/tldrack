"""`lead progress` from a report step (lead/runs.py § A REPORT STEP'S STAGE): it is in no task group, so its stage is the
step's own, and every reader of a change step's stage reads it too."""

import pytest
from lead_fakes import build, launch_and_start, ok, worker_appears


@pytest.fixture
def rack(tmp_path):
    """A run whose one report step has a live worker, and no task group: (service, fake, lead, run id, worker)."""
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=())
    ok(service.handle("step", {"id": "R1", "title": "Read the gate", "brief": "b", "kind": "report"}, lead))
    ok(service.handle("spawn", {"step": "R1"}, lead))
    return service, fake, lead, run_id, worker_appears(service, fake, lead, "R1", run_id)


def events(service, run_id, kind):
    return [e["detail"] for e in service.runs.history(run_id) if e["kind"] == kind]


@pytest.mark.parametrize("beside_a_change", [False, True])
def test_a_report_step_reports_its_stage_with_and_without_a_task_group(rack, beside_a_change):
    service, fake, lead, run_id, worker = rack
    if beside_a_change:
        ok(service.handle("step", {"id": "S1", "title": "s", "brief": "b"}, lead))
        ok(service.handle("spawn", {"step": "S1"}, lead))
        assert service.runs.run(run_id)["group_id"]
    assert ok(service.handle("progress", {"stage": "research", "note": "half read"}, worker)) == {"ok": True, "stage": "research"}
    assert "stage research: half read" in ok(service.handle("status", {}, lead))["text"]
    assert not fake.worktree.reports, "the task group publishes branches; a report step has none to publish"


def test_a_blocked_report_step_wakes_its_lead_once_and_says_why(rack):
    service, _, _, run_id, worker = rack
    status, body = service.handle("progress", {"stage": "blocked", "note": " "}, worker)
    assert status == 400 and body["error"] == "a blocker needs an explanation"
    ok(service.handle("progress", {"stage": "blocked", "note": "no access"}, worker))
    service.tick()
    service.tick()
    assert events(service, run_id, "blocked") == [{"stage": "blocked", "note": "no access"}]


def test_the_saved_report_and_a_new_worker_each_clear_the_stage(rack):
    service, fake, lead, run_id, worker = rack
    ok(service.handle("progress", {"stage": "validate"}, worker))
    ok(service.handle("report", {"text": "# found"}, worker))
    assert "stage validate" not in ok(service.handle("status", {}, lead))["text"]
    ok(service.handle("progress", {"stage": "implement"}, worker))
    fake.drop(worker)
    service.tick()
    ok(service.handle("spawn", {"step": "R1", "follow_up": True}, lead))
    assert service.runs.step(run_id, "R1")["progress"] is None
