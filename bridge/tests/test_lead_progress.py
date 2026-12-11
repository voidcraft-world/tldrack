"""A LEAD's progress on its rack row: the `/snapshot` `plan` key, `{done, total, current, title?}`, from its open
run's steps (lead/service.py `plan_progress`). Closed steps count done, abandoned ones leave the count, a row with
no run carries no key, and a snapshot poll reads the tick's fold, never a step query."""

from lead_fakes import build, launch_and_start, ok, worker_appears

from tldrack.lead.service import plan_progress

SIX = ("S1", "S2", "S3", "S4", "S5", "S6")


def _steps(*states: str) -> list[dict]:
    return [{"step_id": f"S{i}", "title": f"step S{i}", "state": state} for i, state in enumerate(states, 1)]


def test_two_closed_of_five_eligible_reads_2_of_5_and_the_abandoned_step_leaves_the_count():
    steps = _steps("closed", "closed", "pending", "working", "abandoned", "pending")
    assert plan_progress({"title": "Rack scripts"}, steps) == {
        "done": 2,
        "total": 5,
        "current": "step S4",  # the step being worked, ahead of an earlier one still waiting
        "title": "Rack scripts",
    }


def test_current_is_the_first_waiting_step_when_none_is_worked_and_null_when_all_are_closed():
    assert plan_progress({"title": "T"}, _steps("closed", "failed", "pending"))["current"] == "step S2"
    done = plan_progress({"title": "T"}, _steps("closed", "abandoned", "closed"))
    assert done == {"done": 2, "total": 2, "current": None, "title": "T"}


def test_ready_published_and_reported_are_worked_not_done_until_the_close():
    progress = plan_progress({"title": "T"}, _steps("ready", "published", "reported", "reopened"))
    assert (progress["done"], progress["total"], progress["current"]) == (0, 4, "step S1")


def test_no_eligible_step_is_no_chip():
    assert plan_progress({"title": "T"}, []) is None
    assert plan_progress({"title": "T"}, _steps("abandoned", "abandoned")) is None


def test_each_text_is_one_printable_line_the_rack_will_read_and_an_empty_title_is_left_out():
    """The rack drops a source whole on a control character or a text past 200 (ui `parse_progress`)."""
    steps = [{"title": "fix\x00 the\tparser\x7f\nnow " + "x" * 300, "state": "working"}]
    progress = plan_progress({"title": "  "}, steps)
    assert "title" not in progress
    current = progress["current"]
    assert current.startswith("fix the parser now x") and len(current) == 80 and current.endswith("…")
    assert not any(ord(c) < 0x20 or ord(c) == 0x7F for c in current)
    long_title = plan_progress({"title": "y" * 500}, steps)["title"]
    assert len(long_title) == 200


def test_a_lead_row_carries_its_open_runs_progress_and_a_worker_row_and_a_plain_row_carry_none(tmp_path):
    service, fake, _clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=SIX)
    ok(service.handle("spawn", {"step": "S3"}, lead))
    worker = worker_appears(service, fake, lead, "S3", run_id)
    service.runs.update_step(run_id, "S1", state="closed")
    service.runs.update_step(run_id, "S2", state="closed")
    service.runs.update_step(run_id, "S6", state="abandoned")
    service.tick()
    assert service.row_fields({"session": lead})["plan"] == {"done": 2, "total": 5, "current": "step S3", "title": "T"}
    assert "plan" not in service.row_fields({"session": worker}), "the run's progress is its LEAD's row"
    assert service.row_fields({"session": "plain"}) == {}, "a row with no run"


def test_a_launched_lead_with_no_run_yet_carries_no_plan(tmp_path):
    service, fake, _clock = build(tmp_path)
    lead = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    service.tick()
    fields = service.row_fields({"session": lead})
    assert fields["lead"]["run"] is None and "plan" not in fields


def test_a_snapshot_poll_reads_the_ticks_fold_and_queries_no_step(tmp_path):
    service, fake, _clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=SIX[:5])
    service.runs.update_step(run_id, "S1", state="closed")
    service.runs.update_step(run_id, "S2", state="closed")
    service.tick()

    def no_step_reads(*_a, **_k):
        raise AssertionError("a snapshot poll read the steps")

    service.runs.steps = service.runs.step = no_step_reads
    plan = service.row_fields({"session": lead})["plan"]
    assert (plan["done"], plan["total"]) == (2, 5)
    plan["done"] = 99  # a caller's copy: the fold is never handed out to be mutated
    assert service.row_fields({"session": lead})["plan"]["done"] == 2
