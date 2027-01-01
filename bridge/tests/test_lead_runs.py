"""Runs and steps (lead/runs.py) through the service: NEXT, dependencies, the caps, the refusals,
a contradicted assumption reopening work, and routing that waits instead of downgrading."""

import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from click.testing import CliRunner
from lead_fakes import H1, build, worker_appears, launch_and_start, ok, publish
from test_lead_unstarted import unstarted

from tldrack import plan_doc, rack_db
from tldrack.plans import PlanStore
from tldrack.lead import brief
from tldrack.lead import cli as lead_cli
from tldrack.lead.runs import (
    MAX_HOLD_REASON,
    LeadError,
    LeadRuns,
    deps_met,
    kind_token,
    next_actions,
    scope_answer,
    scope_options,
    spawn_cap,
)
from tldrack.lead.keys import LEAD_VERBS as KEYED_VERBS
from tldrack.lead.service import LeadService


def test_a_lead_must_be_launched_as_one(tmp_path):
    service, fake, _ = build(tmp_path)
    fake.row("vc-1", "77777777-7777-4777-8777-777777777777")
    status, body = service.handle("start", {"title": "T", "plan_text": "x"}, "vc-1")
    assert status == 403 and "LEAD" in body["error"]


def test_steps_validate_and_deps_must_exist(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    assert service.handle("step", {"id": "S2", "title": "t", "brief": "b", "after": ["S9"]}, lead)[0] == 400
    assert service.handle("step", {"id": "S1", "title": "t", "brief": "b"}, lead)[0] == 409
    ok(service.handle("step", {"id": "S2", "title": "t", "brief": "b", "after": ["S1"]}, lead))
    assert service.runs.run(run_id)["spawn_cap"] == spawn_cap(2)


def test_a_step_kind_is_change_or_report_and_the_old_names_still_read(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("step", {"id": "S2", "title": "t", "brief": "b", "kind": "report"}, lead))
    # Legacy (step 6.8): `scout` and `ship` were the kinds' names before 0.1.0.
    ok(service.handle("step", {"id": "S3", "title": "t", "brief": "b", "kind": "scout"}, lead))
    ok(service.handle("step", {"id": "S4", "title": "t", "brief": "b"}, lead))
    stored = {sid: service.runs.step(run_id, sid)["kind"] for sid in ("S2", "S3", "S4")}
    assert stored == {"S2": "report", "S3": "report", "S4": "change"}
    status, body = service.handle("step", {"id": "S5", "title": "t", "brief": "b", "kind": "epic"}, lead)
    assert status == 400 and body["error"] == "kind must be change or report"
    assert [kind_token(t) for t in ("change", "ship", "report", "scout", None)] == ["change", "change", "report", "report", None]


def test_a_rack_db_from_before_the_rename_is_migrated_in_place(tmp_path):
    """Legacy (step 6.8): a V2 file keeps its runs, steps and questions under the new names, in one transaction."""
    path = tmp_path / "rack.sqlite"
    conn = sqlite3.connect(path, isolation_level=None)
    for script in rack_db.MIGRATIONS[:2]:
        conn.executescript(script)
    conn.execute("PRAGMA user_version = 2")
    conn.execute(
        "INSERT INTO lead_runs (id, title, lead_identity, parallel_max, spawn_cap, state, created_at, crew_model)"
        " VALUES ('R0001-abcd', 't', 'x', 2, 4, 'open', 0, 'opus')"
    )
    # step 6.8: the rows as a V2 file holds them
    for step_id, kind in (("S1", "ship"), ("S2", "scout")):
        conn.execute(
            "INSERT INTO lead_steps (run_id, step_id, ord, title, brief, kind, lane, after, state, crew_session, observed)"
            " VALUES ('R0001-abcd', ?, 1, 't', 'b', ?, 'claude', '[]', 'working', 'w-1', '{\"crew_live\": true}')",
            (step_id, kind),
        )
    conn.execute(  # step 6.8: the questions' table before the rename
        "INSERT INTO crew_questions VALUES ('q1', 'R0001-abcd', 'S1', 'w-1', 'why?', 1, NULL, 0, 'open', NULL, NULL, NULL)"
    )
    conn.close()
    db = rack_db.RackDb(path)
    with db.read() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == rack_db.SCHEMA_VERSION
        steps = [dict(r) for r in conn.execute("SELECT step_id, kind, worker_session, observed FROM lead_steps ORDER BY step_id")]
        assert steps == [
            {"step_id": "S1", "kind": "change", "worker_session": "w-1", "observed": '{"worker_live": true}'},
            {"step_id": "S2", "kind": "report", "worker_session": "w-1", "observed": '{"worker_live": true}'},
        ]
        assert conn.execute("SELECT worker_model FROM lead_runs").fetchone()[0] == "opus"
        assert conn.execute("SELECT text FROM worker_questions").fetchone()[0] == "why?"


def test_a_change_dependency_waits_for_the_merge(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("step", {"id": "S2", "title": "t", "brief": "b", "after": ["S1"]}, lead))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    status, body = service.handle("spawn", {"step": "S2"}, lead)
    assert status == 409 and "waits for S1" in body["error"]
    worker_appears(service, fake, lead, "S1", run_id)
    branch = service.runs.step(run_id, "S1")["branch"]
    publish(fake, branch)
    fake.worktree.worker(branch)["pr_state"] = "merged"
    service.tick()
    ok(service.handle("spawn", {"step": "S2"}, lead))
    assert fake.worktree.creates[-1]["base"] is not None, "a fresh worker branches from origin/main"


def test_parallel_first_spawns_join_the_same_task_group(tmp_path, monkeypatch):
    service, fake, _ = build(tmp_path)
    steps = ("S1", "S2")
    lead, run_id = launch_and_start(service, fake, steps=steps)
    barrier = threading.Barrier(2, timeout=5)
    origin_base = service._origin_base

    def fetch_together(run, *, spawning):
        assert not run["group_id"]
        barrier.wait()  # both spawns have read the run before either can create its group
        return origin_base(run, spawning=spawning)

    monkeypatch.setattr(service, "_origin_base", fetch_together)
    with ThreadPoolExecutor(max_workers=2) as pool:
        spawns = [pool.submit(service.handle, "spawn", {"step": step}, lead) for step in steps]
        branches = {ok(spawn.result())["branch"] for spawn in spawns}

    assert sum(path == "/group-create" for _, path, _ in fake.worktree.calls) == 1
    group_id = service.runs.run(run_id)["group_id"]
    assert fake.worktree.group["id"] == group_id
    assert {worker["branch"] for worker in fake.worktree.group["workers"]} == branches
    for step in steps:
        worker = worker_appears(service, fake, lead, step, run_id)
        ok(service.handle("progress", {"stage": "validate"}, worker))
        ok(service.handle("ready", {"head": H1}, worker))
    assert {(r["id"], r["branch"], r["stage"]) for r in fake.worktree.reports} == {
        (group_id, branch, stage) for branch in branches for stage in ("validate", "ready")
    }


def test_parallel_cap_parked_steps_and_live_worker_are_refused(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1", "S2", "S3"), parallel=2)
    ok(service.handle("spawn", {"step": "S1"}, lead))
    ok(service.handle("spawn", {"step": "S2"}, lead))
    assert service.handle("spawn", {"step": "S3"}, lead)[0] == 429
    service.inbox.ask(source="lead", run_id=run_id, title="Which?", detail="", blocking=True, steps=["S3"])
    view = ok(service.handle("status", {}, lead))
    assert not any(a["step"] == "S3" and a["verb"] == "spawn" for a in view["next"])
    assert "PARKED" in view["text"]


def test_spawn_routes_lanes_and_never_downgrades(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=())
    ok(service.handle("step", {"id": "A1", "title": "art", "brief": "b", "lane": "codex"}, lead))
    body = ok(service.handle("spawn", {"step": "A1"}, lead))
    assert body["profile"] == "codex"
    assert "prompt" not in fake.worktree.creates[-1], "Codex gets its brief from the typist, not the trust list"
    assert service.typist.pending(body["session"])[0]["kind"] == "brief"
    ok(service.handle("step", {"id": "C1", "title": "logic", "brief": "b"}, lead))
    for summary in fake.summaries:
        if summary["kind"] == "claude":
            summary["cli_found"] = False
    status, body = service.handle("spawn", {"step": "C1"}, lead)
    assert status == 503 and body["code"] == "route_wait"
    assert service.runs.step(run_id, "C1")["state"] == "pending", "it waits; nothing lesser was picked"
    (row,) = [d for d in service.inbox.open_rows(run_id) if d["source"] == "routing"]
    assert row["steps"] == ["C1"]


def test_a_contradicted_assumption_reopens_and_next_says_re_brief(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    key = ok(
        service.handle(
            "escalate", {"title": "Which table?", "detail": "d", "steps": ["S1"], "blocking": False, "assume": "page_cache"}, lead
        )
    )["key"]
    assert (
        service.handle(
            "escalate", {"title": "Which table?", "detail": "d", "steps": ["S1"], "blocking": False, "assume": "page_cache"}, lead
        )[1]["outcome"]
        == "existing"
    )
    result = service.inbox.answer(key, "text", "a new table")
    assert result["reopened"] == ["S1"]
    view = ok(service.handle("status", {}, lead))
    assert ("tell", "S1") in [(a["verb"], a["step"]) for a in view["next"]]
    ok(service.handle("tell", {"step": "S1", "text": "Use a new table (D answer).", "from": key}, lead))
    assert service.runs.step(run_id, "S1")["state"] == "working"
    assert fake.typed[-1][0] == worker and fake.typed[-1][1].startswith("<lead-message")


def test_worker_questions_reach_the_lead_and_escalate_once(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    assert service.handle("ask", {"text": "404 or 410?"}, worker)[0] == 400, "blocking or an assumption"
    qid = ok(service.handle("ask", {"text": "404 or 410?", "blocking": True}, worker))["question"]
    assert ("answer", "S1") in [(a["verb"], a["step"]) for a in ok(service.handle("status", {}, lead))["next"]]
    first = ok(service.handle("escalate", {"question": qid, "blocking": True}, lead))
    assert first["outcome"] == "opened" and service.runs.question(qid)["state"] == "escalated"
    assert "S1" in service.inbox.parked_steps(run_id)
    assert service.handle("ask", {"text": "x", "blocking": True}, lead)[0] == 403, "a lead is not a worker"


def test_end_needs_every_step_finished(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    assert service.handle("end", {}, lead)[0] == 409
    ok(service.handle("abandon", {"step": "S1", "reason": "superseded"}, lead))
    assert ("end", None) in [(a["verb"], a["step"]) for a in ok(service.handle("status", {}, lead))["next"]]
    row = next(r for r in fake.rows if r["session"] == lead)
    row["auto_name"] = "spring-menu-2"
    ok(service.handle("end", {"report": "done"}, lead))
    row["auto_name"] = "other-work"
    assert service.runs.history(run_id)[-1]["detail"]["lead_name"] == "spring-menu-2"


def test_spawn_cap_stops_a_looping_lead(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    for _ in range(spawn_cap(1)):
        ok(service.handle("spawn", {"step": "S1"}, lead))
        service.runs.update_step(run_id, "S1", state="failed")
    assert service.handle("spawn", {"step": "S1"}, lead)[0] == 429


def test_next_actions_is_pure():
    run = {"parallel_max": 1, "spawn_cap": 10, "spawns": 0}
    steps = [
        {"step_id": "S1", "state": "pending", "kind": "ship", "after": [], "branch": None},
        {"step_id": "S2", "state": "pending", "kind": "ship", "after": [], "branch": None},
    ]
    acts = next_actions(run, steps, live={}, workers={}, parked=set(), questions=[])
    assert [(a["verb"], a["step"]) for a in acts] == [("spawn", "S1")], "one slot, one spawn"
    assert deps_met({"after": ["X"]}, {}, set()) is False
    with pytest.raises(LeadError):
        raise LeadError("x", 409)


def test_every_worker_starts_in_auto_mode_claude_codex_and_follow_up(tmp_path):
    # The operator no longer switches each worker by hand: /create asks for `auto` on every door the run
    # spawns through — a fresh Claude worker, a Codex worker, and a follow-up into an existing tree.
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    assert fake.worktree.creates[-1]["permission_mode"] == "auto"
    session = worker_appears(service, fake, lead, "S1", run_id)
    ok(service.handle("step", {"id": "A1", "title": "art", "brief": "b", "lane": "codex"}, lead))
    assert ok(service.handle("spawn", {"step": "A1"}, lead))["profile"] == "codex"
    assert fake.worktree.creates[-1]["permission_mode"] == "auto"
    fake.drop(session)
    ok(service.handle("spawn", {"step": "S1", "follow_up": True}, lead))
    follow_up = fake.worktree.creates[-1]
    assert follow_up["existing"] is True and follow_up["permission_mode"] == "auto"


def test_a_worktree_plugin_that_cannot_start_auto_is_a_restart_not_a_default_mode_worker(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    real = fake.worktree.handle_get

    def old_plugin(path, query):
        status, body = real(path, query)
        if path == "/state":
            body["capabilities"].pop("permission_modes")
        return status, body

    fake.worktree.handle_get = old_plugin
    status, body = service.handle("spawn", {"step": "S1"}, lead)
    assert status == 503 and "restart the bridge" in body["error"]
    assert fake.worktree.creates == [], "nothing was created in the default mode"


# ── the operator's boundary (lead/runs.py § THE OPERATOR'S BOUNDARY) ─────────────────────────────────────────


def wave_plan() -> str:
    """A tldrack plan's data as `lead start` sends it. Waves: 1.1 1.2 │ 2.1 2.2 (parallel, the bounded run's last) │
    3.1 │ 4.1."""
    plan = plan_doc.empty_plan("Waves")
    template = plan["steps"][0]
    shape = {"1.1": [], "1.2": [], "2.1": ["1.1"], "2.2": ["1.2"], "3.1": ["2.1", "2.2"], "4.1": ["3.1"]}
    plan["steps"] = [{**template, "id": sid, "title": f"Step {sid}", "after": after} for sid, after in shape.items()]
    return plan_doc.dumps(plan_doc.checked(plan))


def start_on_plan(service, fake, **scope) -> tuple[str, str]:
    lead = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    if "parallel" in scope:  # the operator's MAX WORKERS first, so the run's cap is not clamped under it
        ok(service.handle("ceiling", {"lead": lead, "parallel": scope["parallel"]}, None))
    body = ok(service.handle("start", {"title": "T", "plan_text": wave_plan(), "plan_path": "/plans/w.plan.html", **scope}, lead))
    return lead, body["run"]


def add(service, lead, step_id: str, plan_step: str | None = None):
    item = {"id": step_id, "title": f"step {step_id}", "brief": "do it", **({"plan_step": plan_step} if plan_step else {})}
    return service.handle("step", item, lead)


def restarted(tmp_path, fake, clock) -> LeadService:
    """The bridge restarted: new stores over the same rack.sqlite and key directory, and the same world (tmux, and
    every conversation in it, outlives the bridge)."""
    rebuilt, _, _ = build(tmp_path, clock)
    rebuilt.bridge, rebuilt.fake = fake.bridge(), fake
    return rebuilt


def sized_plan(count):
    plan = plan_doc.empty_plan("One wave")
    plan["steps"] = [{**plan["steps"][0], "id": f"P{i}"} for i in range(count)]
    return plan_doc.checked(plan)


@pytest.mark.parametrize("size, limit", [(0, 64), (6, 64), (80, 320)])
def test_step_limit_counts_all_registrations_and_survives_restart(tmp_path, size, limit):
    service, fake, clock = build(tmp_path)
    lead = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    text = plan_doc.dumps(sized_plan(size)) if size else "# prose"
    run_id = ok(service.handle("start", {"title": "T", "plan_text": text}, lead))["run"]
    steps = [{"id": f"S{i}", "title": "t", "brief": "b"} for i in range(1, limit + 1)]
    ok(service.handle("step", {"steps": steps[:64]}, lead))
    ok(service.handle("abandon", {"step": "S1", "reason": "superseded"}, lead))
    service = restarted(tmp_path, fake, clock)
    if limit > 64:
        ok(service.handle("step", {"steps": steps[64:]}, lead))
    status = ok(service.handle("status", {}, lead))
    assert status["step_limit"] == limit and f"{limit}/{limit} steps registered" in status["text"]
    (view,) = service.state_view()["runs"]
    assert len(view["steps"]) == view["step_limit"] == limit
    code, body = add(service, lead, f"S{limit + 1}")
    assert code == 400 and f"at most {limit} steps" in body["error"]
    assert service.runs.run(run_id)["spawn_cap"] == spawn_cap(limit)


def test_a_growing_mirror_gives_an_existing_run_room_without_widening_its_wave(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = start_on_plan(service, fake, through_wave=1)
    mirror = PlanStore(tmp_path / "plans")
    service.bridge.plan_for_path = mirror.plan_for_path
    steps = [{"id": f"S{i}", "title": "repair", "brief": "b", "outside_plan": "fix"} for i in range(1, 65)]
    ok(service.handle("step", {"steps": steps}, lead))
    assert service.state_view()["runs"][0]["step_limit"] == 64
    assert add(service, lead, "S65", "1.1")[0] == 400
    mirror.put(service.runs.run(run_id)["plan_path"], sized_plan(85))
    assert "64/340 steps registered" in ok(service.handle("status", {}, lead))["text"]
    assert service.state_view()["runs"][0]["step_limit"] == 340
    assert add(service, lead, "S65", "P1")[0] == 403
    ok(add(service, lead, "S65", "1.1"))


def test_a_bounded_run_keeps_its_wave_across_a_restart_and_an_adoption(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = start_on_plan(service, fake, through_wave=2, parallel=4)
    scope = service.runs.run(run_id)["scope"]
    assert scope["kind"] == "wave" and scope["wave"] == 2 and scope["by"] == "start"
    assert scope["plan_steps"] == ["1.1", "1.2", "2.1", "2.2"], "resolved against the plan's dependency depths"
    for step_id, plan_step in (("S1", "1.1"), ("S2", "1.2"), ("S3", "2.1"), ("S4", "2.2")):
        ok(add(service, lead, step_id, plan_step))
    status, body = add(service, lead, "S5", "3.1")
    assert status == 403 and "3.1 is wave 3" in body["error"] and "through wave 2" in body["error"]
    status, body = service.handle("step", {"id": "S6", "title": "3.1 · the next wave", "brief": "b"}, lead)
    assert status == 403, "the title join counts as naming the plan step"
    status, body = add(service, lead, "S7")
    assert status == 403 and "--outside-plan" in body["error"], "outside the plan is said, never a fallthrough"
    ok(service.handle("step", {"id": "S7", "title": "fix CI", "brief": "b", "outside_plan": "CI is red on main"}, lead))
    text = ok(service.handle("status", {}, lead))["text"]
    assert "· 1 step outside the plan (S7)" in text
    assert [line for line in text.splitlines() if line.startswith("S7 ")][0].endswith("outside the plan: CI is red on main")
    assert {s["step_id"]: s["outside_plan"] for s in service.state_view()["runs"][0]["steps"]} == {
        "S1": None,
        "S2": None,
        "S3": None,
        "S4": None,
        "S7": "CI is red on main",
    }

    # The lead dies, the bridge restarts, and a fresh lead adopts the run.
    fake.drop(lead)
    service = restarted(tmp_path, fake, clock)
    fresh = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    adopted = ok(service.handle("adopt", {"run": run_id}, fresh))
    assert adopted["scope"]["wave"] == 2
    assert "Scope: through wave 2: plan steps 1.1, 1.2, 2.1, 2.2, nothing later (said at start)" in adopted["text"]
    text = ok(service.handle("status", {}, fresh))["text"]
    assert "scope: through wave 2" in text
    assert "through wave 2" in service.hook_prompt(fresh), "every prompt restates it"
    assert service.state_view()["runs"][0]["scope"]["wave"] == 2

    # Both sides of the boundary: the final wave's parallel steps spawn side by side; the next wave is refused.
    nxt = [(a["verb"], a["step"]) for a in ok(service.handle("status", {}, fresh))["next"]]
    assert ("spawn", "S3") in nxt and ("spawn", "S4") in nxt
    ok(service.handle("spawn", {"step": "S3"}, fresh))
    ok(service.handle("spawn", {"step": "S4"}, fresh))
    status, body = add(service, fresh, "S5", "3.1")
    assert status == 403 and "past the operator's boundary" in body["error"]
    status, body = add(service, fresh, "S5", "4.1")
    assert status == 403 and "4.1 is wave 4" in body["error"]


def test_whole_plan_said_or_by_default_takes_any_step(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = start_on_plan(service, fake, whole_plan=True)
    ok(add(service, lead, "S1", "4.1"))
    ok(add(service, lead, "S2"))  # a step the plan does not name: a fix, a follow-on
    assert "scope: the whole plan (said at start)" in ok(service.handle("status", {}, lead))["text"]
    ok(service.handle("spawn", {"step": "S1"}, lead))


def test_a_start_with_no_boundary_records_the_default_and_a_markdown_plan_has_no_waves(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    scope = service.runs.run(run_id)["scope"]
    assert scope == {"kind": "plan", "by": "start", "at": scope["at"], "how": "default"}
    assert "the whole plan (the default at start: no boundary was named)" in ok(service.handle("status", {}, lead))["text"]
    fresh = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    status, body = service.handle("start", {"title": "T", "plan_text": "# prose", "through_wave": 1}, fresh)
    assert status == 400 and "only a tldrack plan has waves" in body["error"]
    status, body = service.handle("start", {"title": "T", "plan_text": wave_plan(), "through_wave": 5}, fresh)
    assert status == 400 and "waves are 1–4" in body["error"]
    status, body = service.handle("start", {"title": "T", "plan_text": wave_plan(), "through_wave": 2, "whole_plan": True}, fresh)
    assert status == 400


def make_historical(service, run_id: str) -> None:
    """The run as a bridge before the scope columns left it: no scope, no waves."""
    with service.runs.db.write() as conn:
        conn.execute("UPDATE lead_runs SET scope = NULL, plan_waves = NULL WHERE id = ?", (run_id,))


def test_a_historical_run_is_unrecorded_until_the_operator_answers_and_then_it_binds(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = start_on_plan(service, fake)
    for step_id, plan_step in (("S1", "1.1"), ("S2", "2.1"), ("S3", "3.1")):
        ok(add(service, lead, step_id, plan_step))
    make_historical(service, run_id)
    fake.drop(lead)
    service = restarted(tmp_path, fake, clock)

    fresh = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    adopted = ok(service.handle("adopt", {"run": run_id}, fresh))
    assert adopted["scope"] is None and "not recorded" in adopted["text"]
    [question] = service.inbox.open_rows(run_id)
    assert question["title"] == f"How far may LEAD run {run_id} go?"
    assert question["options"] == ["Whole plan", "Through wave 3", "No more steps"], "from the deepest wave the run reaches"
    assert question["assumption"] == "No more steps" and not question["blocking"]
    assert service.runs.run(run_id)["plan_waves"]["4.1"] == 4, "read once off the run's frozen plan copy"
    assert question["key"] in adopted["text"]

    status_text = ok(service.handle("status", {}, fresh))["text"]
    assert "scope: not recorded" in status_text and question["key"] in status_text
    assert len(service.inbox.open_rows(run_id)) == 1, "asked once"
    status, body = add(service, fresh, "S4", "1.2")
    assert status == 409 and question["key"] in body["error"], "no new step while unrecorded"
    ok(service.handle("spawn", {"step": "S1"}, fresh))  # the steps it holds still spawn

    # The operator bounds it below a step already registered: that step is refused from now on, follow-up too.
    service.inbox.answer(question["key"], "text", "through wave 2")
    scope = service.runs.run(run_id)["scope"]
    assert scope["kind"] == "wave" and scope["wave"] == 2 and scope["by"] == question["key"]
    view = ok(service.handle("status", {}, fresh))
    assert "the operator set this run's scope: through wave 2" in view["text"]
    assert [a for a in view["next"] if a["step"] == "S3"][0]["verb"] == "hold"
    assert not any(a["verb"].startswith("spawn") and a["step"] == "S3" for a in view["next"])
    status, body = service.handle("spawn", {"step": "S3"}, fresh)
    assert status == 403 and "3.1 is wave 3" in body["error"]
    service.runs.update_step(run_id, "S3", state="reopened")
    status, body = service.handle("spawn", {"step": "S3", "follow_up": True}, fresh)
    assert status == 403, "a follow-up is a spawn too"
    ok(add(service, fresh, "S4", "1.2"))
    ok(service.handle("spawn", {"step": "S2"}, fresh))
    ok(service.handle("abandon", {"step": "S3", "reason": "past the boundary"}, fresh))


def test_a_resumed_lead_hears_the_scope_in_its_first_line(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = start_on_plan(service, fake, through_wave=1)
    fake.drop(lead)
    ok(service.handle("launch", {"profile": "a", "resume": run_id}, None))
    assert "Its scope: through wave 1: plan steps 1.1, 1.2" in fake.spawned[-1]["prompt"]


def test_a_resumed_historical_run_is_asked_for_at_the_launch(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = start_on_plan(service, fake)
    make_historical(service, run_id)
    fake.drop(lead)
    ok(service.handle("launch", {"profile": "a", "resume": run_id}, None))
    assert "Its scope: not recorded" in fake.spawned[-1]["prompt"]
    [question] = service.inbox.open_rows(run_id)
    assert question["session"] == fake.spawned[-1]["name"], "asked as the new lead"


@pytest.mark.parametrize(
    "verb, answer, kind",
    [
        ("option", "Whole plan", "plan"),
        ("option", "No more steps", "registered"),
        ("keep", None, "registered"),
        ("text", "wave 1", "wave"),
        ("text", "2", "wave"),
        ("dismiss", "you decide", "registered"),  # never wider than the question's assumption
    ],
)
def test_every_answer_to_the_scope_question_sets_the_scope(tmp_path, verb, answer, kind):
    service, fake, _ = build(tmp_path)
    lead, run_id = start_on_plan(service, fake)
    ok(add(service, lead, "S1", "1.1"))
    make_historical(service, run_id)
    ok(service.handle("status", {}, lead))
    [question] = service.inbox.open_rows(run_id)
    if verb == "dismiss":
        service.inbox.dismiss(question["key"], answer)
    else:
        service.inbox.answer(question["key"], verb, answer)
    scope = service.runs.run(run_id)["scope"]
    assert scope["kind"] == kind and scope["by"] == question["key"]
    if kind == "registered":
        assert scope["steps"] == ["S1"]
        status, body = add(service, lead, "S2", "1.2")
        assert status == 403 and "no more steps" in body["error"]
        ok(service.handle("spawn", {"step": "S1"}, lead))
    assert service.runs.unwoken(run_id)[-1]["kind"] == "scope", "the lead is woken to read it"
    if verb == "dismiss":
        assert "the operator dismissed" in ok(service.handle("status", {}, lead))["text"]


def test_an_answer_that_names_no_boundary_changes_nothing_and_is_asked_again(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = start_on_plan(service, fake)
    make_historical(service, run_id)
    ok(service.handle("status", {}, lead))
    [first] = service.inbox.open_rows(run_id)
    service.inbox.answer(first["key"], "text", "see how it goes")
    assert service.runs.run(run_id)["scope"] is None
    assert service.runs.unwoken(run_id)[-1]["kind"] == "scope_unclear"
    ok(service.handle("status", {}, lead))
    [second] = service.inbox.open_rows(run_id)
    assert second["key"] != first["key"] and f"Asked before as {first['key']}" in second["detail"]
    service.inbox.answer(second["key"], "text", "Through wave 9")  # past the plan's last wave: no boundary either
    assert service.runs.run(run_id)["scope"] is None


def test_a_lead_asks_to_move_the_boundary_and_only_the_answer_moves_it(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = start_on_plan(service, fake, through_wave=1)
    shown = ok(service.handle("scope", {}, lead))
    assert shown["asked"] is None and "through wave 1" in shown["text"]
    assert service.handle("scope", {"ask": "  "}, lead)[0] == 400
    asked = ok(service.handle("scope", {"ask": "wave 2 is two small steps"}, lead))
    question = service.inbox.get(asked["asked"])
    assert (
        question["title"] == f"Move LEAD run {run_id}'s boundary?"
        and "The lead asks: wave 2 is two small steps" in question["detail"]
    )
    assert question["assumption"] == "Through wave 1", "KEEP keeps the boundary it has"
    assert ok(service.handle("scope", {"ask": "again"}, lead))["asked"] == asked["asked"], "one open question"
    assert add(service, lead, "S1", "2.1")[0] == 403, "asking moves nothing"
    service.inbox.answer(asked["asked"], "option", "Through wave 2")
    ok(add(service, lead, "S1", "2.1"))


def test_scope_words_and_options_are_pure():
    waves = {"1.1": 1, "2.1": 2, "3.1": 3, "4.1": 4, "5.1": 5, "6.1": 6, "7.1": 7}
    assert scope_options(waves, []) == ["Whole plan", *(f"Through wave {n}" for n in range(1, 5)), "No more steps"]
    assert scope_options(waves, [3, 1]) == ["Whole plan", *(f"Through wave {n}" for n in range(3, 7)), "No more steps"]
    assert scope_options({}, []) == ["Whole plan", "No more steps"]
    for typed in ("Through wave 3", "through  WAVE 3", "wave3", "3"):
        assert scope_answer(typed, by="D-1", at=0.0, waves=waves, registered=())["plan_steps"] == ["1.1", "2.1", "3.1"]
    assert scope_answer("wave 3", by="D-1", at=0.0, waves={}, registered=()) is None, "no waves: no wave boundary"
    assert scope_answer("soon", by="D-1", at=0.0, waves=waves, registered=()) is None


def test_a_dismissal_or_keep_never_widens_a_recorded_scope(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = start_on_plan(service, fake, through_wave=1)
    for settle in ("dismiss", "keep"):
        asked = ok(service.handle("scope", {"ask": f"wave 2 please ({settle})"}, lead))["asked"]
        if settle == "dismiss":
            service.inbox.dismiss(asked, "not now")
        else:
            service.inbox.answer(asked, "keep")
        scope = service.runs.run(run_id)["scope"]
        assert scope["kind"] == "wave" and scope["wave"] == 1 and scope["by"] == "start", settle
        assert service.runs.unwoken(run_id)[-1]["kind"] == "scope_kept"
        assert add(service, lead, f"S{settle}", "2.1")[0] == 403
    assert "the scope is unchanged" in ok(service.handle("status", {}, lead))["text"]


def test_a_repair_registered_before_the_scope_runs_and_what_waits_on_it_spawns_once_it_merges(tmp_path):
    """The deadlock case: a step with no plan step, registered before any wave was recorded, with a plan step after it."""
    service, fake, _ = build(tmp_path)
    lead, run_id = start_on_plan(service, fake)
    ok(add(service, lead, "R1"))
    ok(service.handle("step", {"id": "S1", "title": "s", "brief": "b", "plan_step": "2.1", "after": ["R1"]}, lead))
    make_historical(service, run_id)
    ok(service.handle("status", {}, lead))
    [question] = service.inbox.open_rows(run_id)
    service.inbox.answer(question["key"], "option", "Through wave 2")
    assert service.runs.run(run_id)["scope"]["before"] == ["R1"]
    view = ok(service.handle("status", {}, lead))
    assert ("spawn", "R1") in [(a["verb"], a["step"]) for a in view["next"]], "never held: nothing would ever start"
    assert "1 step outside the plan (R1)" in view["text"] and "outside the plan: registered before the scope" in view["text"]
    ok(service.handle("spawn", {"step": "R1"}, lead))
    service.runs.update_step(run_id, "R1", state="reopened")
    ok(service.handle("spawn", {"step": "R1", "follow_up": True}, lead))
    assert service.handle("spawn", {"step": "S1"}, lead)[0] == 409, "S1 waits for the repair's merge"
    fake.worktree.worker(service.runs.step(run_id, "R1")["branch"]).update(pr_state="merged")
    assert ("spawn", "S1") in [(a["verb"], a["step"]) for a in ok(service.handle("status", {}, lead))["next"]]
    ok(service.handle("spawn", {"step": "S1"}, lead))


def test_outside_the_plan_is_said_and_a_step_added_to_the_plan_later_is_past_the_wave(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = start_on_plan(service, fake, through_wave=2)
    # The plan is edited after the run froze its copy: 3.2 joins it. Named by flag or by title, it is refused.
    status, body = add(service, lead, "S1", "3.2")
    assert status == 403 and "3.2 is not in the plan this run froze" in body["error"]
    status, body = service.handle("step", {"id": "S1", "title": "3.2 · auth", "brief": "b"}, lead)
    assert status == 403 and "its title names 3.2" in body["error"]
    status, body = service.handle("step", {"id": "S1", "title": "3.12 python bump", "brief": "b", "outside_plan": "x"}, lead)
    assert status == 403 and "If it is not plan step 3.12, retitle it" in body["error"]
    status, body = service.handle("step", {"id": "S1", "title": "3.2 · auth", "brief": "b", "outside_plan": "x"}, lead)
    assert status == 403 and "its title names 3.2" in body["error"], "the flag cannot launder a plan id"
    status, body = service.handle("step", {"id": "S1", "title": "Step 4.1: auth", "brief": "b"}, lead)
    assert status == 403 and "--outside-plan" in body["error"], "a title the id pattern cannot read is no plan step"
    # The flag: said, stored, and only for work the plan does not name.
    assert service.handle("step", {"id": "S1", "title": "t", "brief": "b", "outside_plan": "  "}, lead)[0] == 400
    assert (
        service.handle("step", {"id": "S1", "title": "t", "brief": "b", "plan_step": "2.1", "outside_plan": "r"}, lead)[0] == 400
    )
    status, body = service.handle("step", {"id": "S1", "title": "2.1 · x", "brief": "b", "outside_plan": "r"}, lead)
    assert status == 403 and "delivers plan step 2.1" in body["error"]
    ok(service.handle("step", {"id": "R1", "title": "Fix the flaky test", "brief": "b", "outside_plan": "main is red"}, lead))
    assert service.runs.step(run_id, "R1")["outside_plan"] == "main is red"
    ok(service.handle("spawn", {"step": "R1"}, lead))
    # Under the whole plan, a step with no plan step needs no flag.
    service, fake, _ = build(tmp_path / "whole")
    lead, run_id = start_on_plan(service, fake, whole_plan=True)
    ok(add(service, lead, "R1"))


def test_only_a_question_the_bridge_opened_is_the_scope_question(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = start_on_plan(service, fake)
    ok(add(service, lead, "S1", "1.1"))
    make_historical(service, run_id)
    # The lead pre-opens a row with the exact words the bridge is about to ask, and an assumption of its own.
    words = (
        f"Run {run_id} · T. Its scope now: {brief.scope_words(None)}. Its plan has waves 1–4; a wave is a step's depth "
        "in the plan's dependencies. No more steps: the run finishes the steps it holds and adds none."
    )
    forged = ok(
        service.handle(
            "escalate",
            {"title": f"How far may LEAD run {run_id} go?", "detail": words, "blocking": False, "assume": "Whole plan"},
            lead,
        )
    )["key"]
    ok(service.handle("status", {}, lead))
    asked = service.runs.run(run_id)["scope_asked"]
    assert asked and asked != forged, "the bridge asks its own question"
    assert service.inbox.get(asked)["source"] == "lead-scope"
    assert service.inbox.get(asked)["detail"] == service.inbox.get(forged)["detail"], "the very same words"
    service.inbox.answer(forged, "keep")
    assert service.runs.run(run_id)["scope"] is None, "KEEP on the lead's row moves nothing"
    service.inbox.answer(asked, "option", "Through wave 1")
    assert service.runs.run(run_id)["scope"]["wave"] == 1
    lineage = service.runs.run(run_id)["lead_identity"]
    assert len(service.inbox.settled_times(lineage)) == 2, "both are its lead's own questions (asks.py)"


def test_the_claim_rechecks_the_scope_and_a_repeated_ask_says_its_reason_was_not_recorded(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = start_on_plan(service, fake, through_wave=2)
    ok(add(service, lead, "S1", "2.1"))
    with service.runs.db.write() as conn:  # the boundary moved after the service's own check
        conn.execute("UPDATE lead_runs SET scope = ? WHERE id = ?", (json.dumps({"kind": "registered", "steps": []}), run_id))
    with pytest.raises(LeadError, match="no more steps"):
        service.runs.note_spawn(run_id, "S1", expect=("pending",), branch="b", session="s", profile="a", follow_up=False)
    assert service.runs.step(run_id, "S1")["state"] == "pending" and service.runs.run(run_id)["spawns"] == 0

    service, fake, _ = build(tmp_path / "ask")
    lead, run_id = start_on_plan(service, fake, through_wave=1)
    first = ok(service.handle("scope", {"ask": "wave 2 is small"}, lead))
    assert first["text"].startswith(f"Asked the operator in {first['asked']}.")
    again = ok(service.handle("scope", {"ask": "and urgent"}, lead))
    assert again["asked"] == first["asked"]
    assert f"{first['asked']} is already open, so your reason was not recorded" in again["text"]
    assert "and urgent" not in service.inbox.get(first["asked"])["detail"]


def test_a_respawn_reads_the_scope_again_before_it_kills_the_worker(tmp_path):
    service, fake, _clock, lead, run_id, sessions = unstarted(tmp_path)
    looked = service.bridge.capture

    def narrowed_meanwhile(session):  # the operator's answer lands while the respawn checks the pane
        with service.runs.db.write() as conn:
            conn.execute("UPDATE lead_runs SET scope = ? WHERE id = ?", (json.dumps({"kind": "registered", "steps": []}), run_id))
        return looked(session)

    service.bridge.capture = narrowed_meanwhile
    status, body = service.handle("spawn", {"step": "S1", "respawn": True}, lead)
    assert status == 403 and "its worker lives" in body["error"]
    assert fake.killed == [] and any(r["session"] == sessions["S1"] for r in fake.rows), "no kill without a successor"
    assert service.runs.step(run_id, "S1")["attempts"] == 1


def test_a_step_naming_a_later_plan_step_is_not_grandfathered_when_the_wave_is_set(tmp_path):
    """Under the whole plan a step may name plan step 5.1, added to the plan after the run froze its copy. When the
    operator then bounds the run, that step is later plan work, refused like 4.1, and only a true repair is kept."""
    service, fake, _ = build(tmp_path)
    lead, run_id = start_on_plan(service, fake, whole_plan=True)
    ok(add(service, lead, "S1", "5.1"))
    ok(service.handle("step", {"id": "S2", "title": "5.1 · auth", "brief": "b"}, lead))
    ok(add(service, lead, "S3", "4.1"))
    ok(add(service, lead, "R1"))
    asked = ok(service.handle("scope", {"ask": "the operator wants a stop after wave 2"}, lead))["asked"]
    service.inbox.answer(asked, "text", "Through wave 2")  # below the steps it reaches, so typed, not a button
    assert service.runs.run(run_id)["scope"]["before"] == ["R1"]
    for step_id in ("S1", "S2", "S3"):
        status, body = service.handle("spawn", {"step": step_id}, lead)
        assert status == 403, step_id
        assert "--outside-plan" not in body["error"], "a registered step cannot take the flag"
    for step_id, why in (("S1", "plan step 5.1, which is not in the plan"), ("S2", "plan step 5.1"), ("S3", "4.1 is wave 4")):
        error = service.handle("spawn", {"step": step_id}, lead)[1]["error"]
        assert why in error, (step_id, error)
    error = service.handle("spawn", {"step": "S1"}, lead)[1]["error"]
    assert "`lead abandon S1`" in error and "`lead scope --ask" in error
    ok(service.handle("spawn", {"step": "R1"}, lead))
    holds = {a["step"] for a in ok(service.handle("status", {}, lead))["next"] if a["verb"] == "hold"}
    assert holds == {"S1", "S2", "S3"}


def test_lead_scope_is_a_keyed_verb_and_a_pane_name_never_reaches_it(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = start_on_plan(service, fake, through_wave=1)
    assert "scope" in KEYED_VERBS
    status, body = LeadService.handle(service, "scope", {"ask": "wave 2 please"}, lead, None, (f"%{lead}", lead))
    assert status == 403, body
    assert service.inbox.open_rows(run_id) == [], "nothing asked for a pane-name-only claim"
    status, body = LeadService.handle(service, "scope", {}, lead, None, None)
    assert status == 403, body
    assert "through wave 1" in ok(service.handle("scope", {}, lead))["text"], "with its key it answers"


def test_a_failed_scope_question_never_fails_an_adoption_or_a_resume(tmp_path):
    """The adoption (or the resume) has committed when the scope is asked: a lead that now holds the run reads that
    it does, and that the question was not asked; `lead status` asks again."""
    service, fake, clock = build(tmp_path)
    lead, run_id = start_on_plan(service, fake)
    make_historical(service, run_id)
    fake.drop(lead)
    service = restarted(tmp_path, fake, clock)
    real_ask = service.inbox.ask

    def refused(**_):
        raise sqlite3.OperationalError("database is locked")

    service.inbox.ask = refused
    fresh = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    adopted = ok(service.handle("adopt", {"run": run_id}, fresh))
    assert service.runs.run(run_id)["lead_session"] == fresh, "the adoption stands"
    assert "database is locked" in adopted["scope_ask_failed"] and "lead scope` asks again" in adopted["text"]
    assert service.inbox.open_rows(run_id) == []

    service.inbox.ask = real_ask
    ok(service.handle("status", {}, fresh))
    [question] = service.inbox.open_rows(run_id)
    assert question["source"] == "lead-scope", "status asked again"

    # A resume after its lead is gone: the launch answers 201 for the lead it started.
    service.inbox.answer(question["key"], "text", "not sure yet")  # unclear: still unrecorded, nothing open
    assert service.runs.run(run_id)["scope"] is None and service.inbox.open_rows(run_id) == []
    service.inbox.ask = refused
    fake.drop(fresh)
    resumed = ok(service.handle("launch", {"profile": "auto", "resume": run_id}, None))
    assert resumed["run"] == run_id and "database is locked" in resumed["scope_ask_failed"]


def test_a_spawn_past_the_boundary_with_a_full_cap_hears_both(tmp_path):
    """The scope and the cap (at or under the operator's ceiling) each refuse a spawn; neither hides the other."""
    service, fake, _ = build(tmp_path)
    lead, run_id = start_on_plan(service, fake, whole_plan=True, parallel=1)
    ok(add(service, lead, "S1", "1.1"))
    ok(add(service, lead, "S3", "2.1"))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    asked = ok(service.handle("scope", {"ask": "stop after wave 1"}, lead))["asked"]
    service.inbox.answer(asked, "text", "through wave 1")
    status, body = service.handle("spawn", {"step": "S3"}, lead)
    assert status == 403
    assert "2.1 is wave 2" in body["error"] and "workers are live (cap 1)" in body["error"], body["error"]
    ok(add(service, lead, "S2", "1.2"))
    status, body = service.handle("spawn", {"step": "S2"}, lead)
    assert status == 429 and "cap 1" in body["error"] and "boundary" not in body["error"], "inside the scope: the cap alone"


# ── a held run (runs.py § A HELD RUN) ───────────────────────────────────────


def test_a_held_next_is_one_line_ahead_of_every_verb():
    hold = {"at": 1_900_000_000.0, "by": "lead-a", "reason": "operator: wait for me"}
    run = {"parallel_max": 3, "spawn_cap": 10, "spawns": 1, "hold": hold}
    steps = [
        {"step_id": "S1", "state": "working", "kind": "change", "after": [], "branch": "b1"},
        {"step_id": "S2", "state": "pending", "kind": "change", "after": [], "branch": None},
        {"step_id": "S3", "state": "closed", "kind": "change", "after": [], "branch": "b3"},
    ]
    question = {"id": "Q-1", "step_id": "S1"}
    acts = next_actions(run, steps, live={"S1": {"state": "free"}}, workers={}, parked=set(), questions=[question])
    (only,) = acts
    assert only["verb"] == "held" and only["step"] is None
    assert '"operator: wait for me"' in only["line"] and "S1 keep working" in only["line"]
    assert "1 worker question waits above" in only["line"] and "wait for the operator's own prompt" in only["line"]
    assert "lead resume" not in only["line"], "NEXT hands a compacted lead no command that lifts the hold"
    closed = [{**s, "state": "closed"} for s in steps]
    assert [a["verb"] for a in next_actions({**run, "hold": None}, closed, live={}, workers={}, parked=set(), questions=[])] == [
        "end"
    ]
    assert [a["verb"] for a in next_actions(run, closed, live={}, workers={}, parked=set(), questions=[])] == ["held"]


def test_hold_and_resume_are_keyed_verbs_with_a_reason_and_a_pane_name_never_reaches_them(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    assert {"hold", "resume"} <= KEYED_VERBS
    status, _ = LeadService.handle(service, "hold", {"reason": "x"}, lead, None, (f"%{lead}", lead))
    assert status == 403 and service.runs.run(run_id)["hold"] is None
    assert service.handle("resume", {"operator_said": "x"}, lead)[0] == 409, "nothing to resume"
    assert service.handle("hold", {}, lead)[0] == 400
    ok(service.handle("hold", {"reason": "operator: pause"}, lead))
    status, body = service.handle("resume", {"operator_said": ""}, lead)
    assert status == 400 and "quote their own prompt" in body["error"], "no words of the operator's, no resume"
    assert service.handle("resume", {"reason": "my own call"}, lead)[0] == 400, "a lead's own reason is not their words"
    assert service.runs.run(run_id)["hold"]["by"] == lead
    for verb, flag in (("hold", "--reason"), ("resume", "--operator-said")):
        result = CliRunner().invoke(lead_cli.lead, [verb])
        assert result.exit_code == 2 and flag in result.output, "the CLI asks for the operator's words"


def test_two_holds_at_once_set_it_once_and_two_resumes_lift_it_once(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    barrier = threading.Barrier(8)
    outcomes: list[str] = []

    def race(call):
        barrier.wait()
        try:
            call()
            outcomes.append("ok")
        except LeadError as err:
            outcomes.append(str(err.status))

    calls = (
        lambda n: service.runs.hold(run_id, by=lead, reason=f"r{n}"),
        lambda n: service.runs.lift_hold(run_id, by=lead, operator_said=f"r{n}"),
    )
    for call in calls:
        outcomes.clear()
        threads = [threading.Thread(target=race, args=(lambda c=call, n=n: c(n),)) for n in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert sorted(outcomes) == ["409"] * 7 + ["ok"]
    kinds = [e["kind"] for e in service.runs.history(run_id, 100)]
    assert kinds.count("hold") == 1 and kinds.count("hold_lifted") == 1


def test_a_rack_db_from_before_the_hold_reads_every_run_as_not_held(tmp_path):
    path = tmp_path / "rack.sqlite"
    # The file as it stood the rung before the hold's, wherever that rung sits on the ladder.
    (before,) = [n for n, rung in enumerate(rack_db.MIGRATIONS) if "ADD COLUMN hold " in rung]
    conn = sqlite3.connect(path)
    for rung in rack_db.MIGRATIONS[:before]:
        conn.executescript(rung)
    conn.execute(f"PRAGMA user_version = {before}")
    conn.execute(
        "INSERT INTO lead_runs (id, title, plan_path, plan_sha256, lead_identity, lead_session, parallel_max, spawn_cap, "
        "state, created_at, base) VALUES ('R0101-abcd', 't', '/p', 'x', 'i', 's', 3, 2, 'open', 1.0, 'main')"
    )
    conn.commit()
    conn.close()
    runs = LeadRuns(rack_db.RackDb(path))
    assert runs.run("R0101-abcd")["hold"] is None
    assert runs.hold("R0101-abcd", by="s", reason="operator: stop")["hold"]["reason"] == "operator: stop"


def test_a_respawn_reads_the_hold_again_before_it_kills_the_worker(tmp_path):
    service, fake, _clock, lead, run_id, sessions = unstarted(tmp_path)
    looked = service.bridge.capture

    def held_meanwhile(session):  # the operator's hold lands while the respawn checks the pane
        if service.runs.run(run_id)["hold"] is None:
            service.runs.hold(run_id, by=lead, reason="operator: stop")
        return looked(session)

    service.bridge.capture = held_meanwhile
    status, body = service.handle("spawn", {"step": "S1", "respawn": True}, lead)
    assert status == 409 and "held since" in body["error"], body
    assert fake.killed == [] and any(r["session"] == sessions["S1"] for r in fake.rows), "no kill without a successor"
    assert service.runs.step(run_id, "S1")["attempts"] == 1


def test_what_a_hold_still_allows(tmp_path):
    """runs.py § A HELD RUN: every verb that does not advance the run past the operator's stop still works."""
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1", "S2", "S3"))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    branch = service.runs.step(run_id, "S1")["branch"]
    publish(fake, branch)
    fake.worktree.worker(branch).update(pr_state="merged")
    service.tick()
    qid = ok(service.handle("ask", {"text": "which table?", "blocking": True}, worker))["question"]
    ok(service.handle("hold", {"reason": "operator: review first"}, lead))

    ok(service.handle("step", {"id": "S4", "title": "step S4", "brief": "do it"}, lead))  # registered, not started
    ok(service.handle("tell", {"step": "S1", "text": "Use the new table.", "question": qid}, lead))
    key = ok(service.handle("escalate", {"title": "Which store?", "detail": "d", "blocking": False, "assume": "sqlite"}, lead))[
        "key"
    ]
    ok(service.handle("cap", {"parallel": 2}, lead))
    asked = ok(service.handle("scope", {"ask": "S5 needs the next wave"}, lead))
    ok(service.handle("abandon", {"step": "S3", "reason": "the operator dropped it"}, lead))
    ok(service.handle("close", {"step": "S1"}, lead))  # done work is finished; nothing new starts

    run = service.runs.run(run_id)
    assert run["hold"]["reason"] == "operator: review first" and run["parallel_max"] == 2
    assert service.runs.step(run_id, "S1")["state"] == "closed" and service.runs.step(run_id, "S3")["state"] == "abandoned"
    assert service.runs.step(run_id, "S4")["state"] == "pending" and key and asked["asked"]
    assert [a["verb"] for a in ok(service.handle("status", {}, lead))["next"]] == ["held"], "still held, still one line"
    assert service.handle("spawn", {"step": "S4"}, lead)[0] == 409


def test_a_hold_pressed_during_a_respawns_kill_waits_for_its_successor_to_be_claimed(tmp_path):
    service, fake, _clock, lead, run_id, sessions = unstarted(tmp_path)
    kill = service.bridge.kill
    holding: list[threading.Thread] = []

    def held_mid_kill(session):  # the operator's hold arrives between the kill and the claim
        answer = kill(session)
        thread = threading.Thread(target=lambda: service.handle("hold", {"reason": "operator: stop"}, lead))
        thread.start()
        holding.append(thread)
        thread.join(0.3)
        assert thread.is_alive(), "the hold waits for the respawn's block: it cannot land between kill and claim"
        return answer

    service.bridge.kill = held_mid_kill
    ok(service.handle("spawn", {"step": "S1", "respawn": True}, lead))
    holding[0].join(5)
    step = service.runs.step(run_id, "S1")
    assert step["attempts"] == 2 and fake.killed == [sessions["S1"]], "the successor was claimed before the hold"
    assert service.runs.run(run_id)["hold"]["reason"] == "operator: stop", "and the hold landed right after"


def test_a_hold_reason_is_cut_in_code_points_the_schema_reads(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("hold", {"reason": "\U0001f6d1" * 500}, lead))
    reason = service.runs.run(run_id)["hold"]["reason"]
    assert len(reason) == MAX_HOLD_REASON and reason.endswith("…"), "schemas/src/lead.ts reads 400 code points"
