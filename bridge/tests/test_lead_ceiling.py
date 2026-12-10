"""A lead's worker ceiling (lead/runs.py § THE WORKER CEILING): the operator's MAX WORKERS stepper sets it, the run's
cap stays the lead's at or under it, and the invariant `parallel_max <= ceiling` holds at every write. The route's
wall (the decision secret) is tested beside the merge setting's, in test_lead_merge.py."""

import sqlite3

import pytest
from lead_fakes import build, launch_and_start, ok

from tldrack import rack_db
from tldrack.lead.brief import ceiling_line
from tldrack.lead.runs import DEFAULT_PARALLEL, MAX_PARALLEL


def set_ceiling(service, lead, n):
    """The pane stepper: the operator's page names the lead, and no pane of its own."""
    return ok(service.handle("ceiling", {"lead": lead, "parallel": n}, None))


def launch(service):
    return ok(service.handle("launch", {"profile": "auto"}, None))["session"]


def start(service, lead, **extra):
    return ok(service.handle("start", {"title": "T", "plan_text": "# plan", **extra}, lead))


def test_a_v10_file_gains_the_ceiling_columns_and_keeps_its_leads(tmp_path):
    path = tmp_path / "rack.sqlite"
    conn = sqlite3.connect(path, isolation_level=None)
    for script in rack_db.MIGRATIONS[:10]:
        conn.executescript(script)
    conn.execute("PRAGMA user_version = 10")
    conn.execute("INSERT INTO lead_sessions (identity, session, launched_at, merge) VALUES ('id-1', 'lead-a', 0, 'auto')")
    conn.close()
    db = rack_db.RackDb(path)
    with db.read() as conn:
        # Every rung from V11 on ran: the ceiling's is V11, and the ones after it must keep these columns too.
        assert conn.execute("PRAGMA user_version").fetchone()[0] == rack_db.SCHEMA_VERSION >= 11
        row = dict(conn.execute("SELECT merge, ceiling, ceiling_set_at FROM lead_sessions").fetchone())
    assert row == {"merge": "auto", "ceiling": None, "ceiling_set_at": None}, "never set: the default applies"


def test_a_lead_starts_at_the_default_and_a_run_with_no_cap_takes_the_ceiling(tmp_path):
    service, _fake, _ = build(tmp_path)
    lead = launch(service)
    assert service.merge_view(lead)["ceiling"] == DEFAULT_PARALLEL
    assert service.merge_view(lead)["run_cap"] is None, "no run yet"
    set_ceiling(service, lead, 5)
    body = start(service, lead)
    assert body["parallel"] == 5 and "clamped_from" not in body
    view = service.merge_view(lead)
    assert (view["ceiling"], view["ceiling_max"], view["run_cap"], view["worker_live"]) == (5, MAX_PARALLEL, 5, 0)


def test_a_cap_above_the_ceiling_is_clamped_at_start_and_refused_after(tmp_path):
    service, _fake, _ = build(tmp_path)
    lead = launch(service)
    set_ceiling(service, lead, 2)
    body = start(service, lead, parallel=6)
    assert (body["parallel"], body["clamped_from"]) == (2, 6), "a start never fails over a number; it says so"
    status, refused = service.handle("cap", {"parallel": 3}, lead)
    assert status == 409 and "ceiling is 2" in refused["error"]
    assert ok(service.handle("cap", {"parallel": 1}, lead))["ceiling"] == 2, "under it is the lead's own call"


def test_lowering_the_ceiling_lowers_the_run_cap_and_kills_nobody(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1", "S2", "S3"))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    ok(service.handle("spawn", {"step": "S2"}, lead))
    body = set_ceiling(service, lead, 1)
    assert (body["ceiling"], body["run_cap"], body["lowered_from"]) == (1, 1, 3)
    assert fake.killed == [], "lowering kills nobody"
    assert service.handle("spawn", {"step": "S3"}, lead)[0] == 429, "it holds new spawns"
    caps = [e["detail"] for e in service.runs.history(run_id, 50) if e["kind"] == "cap"]
    assert caps == [{"from": 3, "to": 1, "by": "ceiling"}]
    status = ok(service.handle("status", {}, lead))["text"]
    assert "worker cap 3 → 1 (the operator lowered your ceiling)" in status
    assert "· ceiling 1 ·" in status


def test_raising_the_ceiling_leaves_the_run_cap_to_the_lead(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",), parallel=2)
    body = set_ceiling(service, lead, 6)
    assert (body["ceiling"], body["run_cap"], body["lowered_from"]) == (6, 2, None)
    assert not [e for e in service.runs.history(run_id, 50) if e["kind"] == "cap"], "no event: nothing changed"
    assert ceiling_line(6) in service.hook_prompt(lead), "the lead hears it on its next prompt"
    assert ok(service.handle("cap", {"parallel": 6}, lead))["parallel"] == 6


def test_a_new_lead_starts_on_the_last_ceiling_set_on_any_lead(tmp_path):
    service, _fake, _ = build(tmp_path)
    first = launch(service)
    set_ceiling(service, first, 4)
    set_ceiling(service, first, 7)
    second = launch(service)
    assert service.merge_view(second)["ceiling"] == 7
    set_ceiling(service, second, 2)
    assert service.merge_view(first)["ceiling"] == 7, "each lead keeps its own once set"


def test_the_lead_hears_its_ceiling_with_or_without_a_run(tmp_path):
    service, fake, _ = build(tmp_path)
    lead = launch(service)
    assert ceiling_line(DEFAULT_PARALLEL) in service.hook_prompt(lead)
    assert ceiling_line(DEFAULT_PARALLEL) in ok(service.handle("status", {}, lead))["text"]
    set_ceiling(service, lead, 4)
    assert ceiling_line(4) in service.hook_prompt(lead)


@pytest.mark.parametrize("bad", [0, MAX_PARALLEL + 1, "4", True, None, 2.5])
def test_the_ceiling_is_bounded(tmp_path, bad):
    service, _fake, _ = build(tmp_path)
    lead = launch(service)
    status, body = service.handle("ceiling", {"lead": lead, "parallel": bad}, None)
    assert status == 400 and f"1–{MAX_PARALLEL}" in body["error"]
    assert service.merge_view(lead)["ceiling"] == DEFAULT_PARALLEL


def test_only_the_operator_names_a_live_lead(tmp_path):
    service, fake, _ = build(tmp_path)
    lead = launch(service)
    fake.row("vc-7", "77777777-7777-4777-8777-777777777777")
    refused = service.handle("ceiling", {"lead": lead, "parallel": 8}, lead)
    assert refused[0] == 403 and "operator" in refused[1]["error"], "a lead never raises its own ceiling"
    from_pane = service.handle("ceiling", {"lead": lead, "parallel": 8}, None, pane=("%9", lead))
    assert from_pane[0] == 403, "a pane that names no session is still a pane, as for REKEY"
    assert service.handle("ceiling", {"lead": "vc-7", "parallel": 2}, None)[0] == 404
    assert service.handle("ceiling", {"parallel": 2}, None)[0] == 400
    assert service.merge_view(lead)["ceiling"] == DEFAULT_PARALLEL
