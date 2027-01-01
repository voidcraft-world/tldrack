"""The LEAD's hooks (lead/service.py): a lead's edit is refused, a worker's AskUserQuestion goes to its
lead, both roles are restated on every prompt, and nobody else is touched."""

from lead_fakes import build, worker_appears, launch_and_start, ok

ASK = {
    "tool_name": "AskUserQuestion",
    "tool_input": {
        "questions": [{"question": "404 or 410 for a deleted world?", "options": [{"label": "404"}, {"label": "410"}]}]
    },
}


def decision(answer):
    return (answer or {}).get("hookSpecificOutput", {}).get("permissionDecision")


def test_lead_edits_are_denied_and_worker_questions_go_to_the_lead(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    fake.row("vc-7", "88888888-8888-4888-8888-888888888888")
    service.tick()

    assert decision(service.hook_tool(lead, {"tool_name": "Edit"})) == "deny"
    assert decision(service.hook_tool(lead, {"tool_name": "Write"})) == "deny"
    assert service.hook_tool(lead, {"tool_name": "Bash"}) is None
    assert service.hook_tool(worker, {"tool_name": "Edit"}) is None, "a worker does the work"
    assert service.hook_tool("vc-7", {"tool_name": "Edit"}) is None and service.hook_tool("vc-7", ASK) is None

    answer = service.hook_tool(worker, ASK)
    assert decision(answer) == "deny"
    (question,) = service.runs.questions(run_id)
    assert question["step_id"] == "S1" and question["blocking"] == 1 and "410" in question["text"]
    assert question["id"] in answer["hookSpecificOutput"]["permissionDecisionReason"]

    assert "LEAD" in service.hook_prompt(lead) and run_id in service.hook_prompt(lead)
    assert "worker" in service.hook_prompt(worker) and service.hook_prompt("vc-7") is None
    assert service.row_fields({"session": lead}) == {
        # The run's progress chip (lead/service.py `plan_progress`): its one step is being worked.
        "plan": {"done": 0, "total": 1, "current": "step S1", "title": "T"},
        "lead": {"run": run_id, "open_decisions": 0, "merge": "manual", "stalled": None, "hold": None},
    }
    fields = {"run": run_id, "step": "S1"}
    # Legacy (step 6.8): /snapshot still carries the worker's block under its old key, for one release.
    assert service.row_fields({"session": worker}) == {"worker": fields, "crew": fields}
    assert service.row_fields({"session": "vc-7"}) == {}


def test_the_row_of_an_idle_lead_names_the_run_it_ended_last_by_its_lineage_alone(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, first = launch_and_start(service, fake, steps=())
    row = next(r for r in fake.rows if r["session"] == lead)
    plain = fake.row("vc-7", "88888888-8888-4888-8888-888888888888")
    unused = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    never = next(r for r in fake.rows if r["session"] == unused)

    def told(of, by=service):
        by.meet(fake.rows)  # as a snapshot does; with no run open, no tick reads the roles
        return by.row_fields(of)

    assert told(row)["lead"]["run"] == first and "last_run" not in told(row)["lead"], "an open run has no other beside it"
    ok(service.handle("end", {"report": "done"}, lead))
    idle = {"run": None, "last_run": first, "open_decisions": 0, "merge": "manual", "stalled": None, "hold": None}
    assert told(row) == {"lead": idle}, "its id alone, and nothing that reads as a live run"
    assert told(plain) == {}
    assert told(never)["lead"]["run"] is None and "last_run" not in told(never)["lead"], "a lead that never led"

    clock.sleep(60)
    later = {"lead_identity": row["lineage"]["id"], "lead_session": lead, "profile": "a", "plan_path": None, "plan_text": "# p"}
    other = service.runs.start(title="T2", run_dir=lambda run: tmp_path / run, **later)["id"]
    service.tick()
    assert told(row)["lead"]["run"] == other and "last_run" not in told(row)["lead"]
    service.runs.end(other, None)
    restarted, _, _ = build(tmp_path, clock, fake=fake, db=service.runs.db)
    restarted.tick()
    assert told(row, restarted)["lead"] == {**idle, "last_run": other}, "the last of several, after a restart too"

    # The lead is closed and its name is free: a session that takes it has led nothing, a coordinator included.
    fake.drop(lead)
    newer = fake.row(lead, "99999999-9999-4999-8999-999999999999")
    assert "last_run" not in restarted.row_fields(newer)["lead"], "not even before the roles are read again"
    assert told(newer, restarted) == {}
    restarted.runs.note_lead("99999999-9999-4999-8999-999999999999", lead, None)
    restarted._met = None
    assert told(newer, restarted)["lead"]["run"] is None and "last_run" not in told(newer, restarted)["lead"]
