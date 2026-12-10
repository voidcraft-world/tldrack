"""The zero-token watcher (lead/watcher.py) and the wake: events on transitions only, nothing for a
busy worker or a pending check, persisted facts across a restart, one coalesced line per wake, and a
worker that never started told to its lead."""

import pytest

from lead_fakes import CLAUDE_BOX, H1, build, worker_appears, launch_and_start, ok, publish

from tldrack.lead.watcher import NEVER_STARTED_SECONDS, SPAWN_GRACE_SECONDS, worker_facts, observe
from tldrack.pane_typist import TYPED_UNSEEN, UNSUBMITTED

ID = "11111111-1111-4111-8111-111111111111"
WORKER = "22222222-2222-4222-8222-222222222222"


def step(state="working", observed=None, **kw):
    return {"state": state, "observed": observed or {}, "worker_lineage": WORKER, **kw}


def facts(row_state="busy", **worker):
    row = {"live": True, "state": row_state, "lineage": {"id": WORKER, "parent_id": ID}}
    return worker_facts(row, worker)


def run_observe(s, f, **kw):
    return observe(s, f, run_identity=ID, now=100.0, spawned_at=0.0, create_error=None, open_question=False, **kw)


def test_spawning_becomes_working_when_its_worker_appears():
    updates, events = observe(
        step("spawning", worker_lineage=None),
        facts(),
        run_identity=ID,
        now=1.0,
        spawned_at=0.0,
        create_error=None,
        open_question=False,
    )
    assert updates["state"] == "working" and updates["worker_lineage"] == WORKER and events == []


def test_a_create_error_or_a_worker_that_never_appears_fails_the_step():
    gone = worker_facts(None, {})
    assert (
        observe(
            step("spawning"), gone, run_identity=ID, now=1.0, spawned_at=0.0, create_error="bootstrap failed", open_question=False
        )[1][0][0]
        == "failed"
    )
    assert (
        observe(
            step("spawning"),
            gone,
            run_identity=ID,
            now=SPAWN_GRACE_SECONDS + 1,
            spawned_at=0.0,
            create_error=None,
            open_question=False,
        )[1][0][0]
        == "failed"
    )
    assert observe(step("spawning"), gone, run_identity=ID, now=10.0, spawned_at=0.0, create_error=None, open_question=False) == (
        {},
        [],
    )


def test_events_fire_on_transitions_only():
    f1 = facts(stage="implement")
    updates, events = run_observe(step(), f1)
    assert events == [] and updates["observed"]["stage"] == "implement"
    again = run_observe(step(observed=updates["observed"]), f1)
    assert again == ({}, []), "nothing changed: no event, no write"
    f2 = facts(stage="ready", head="a" * 40)
    updates, events = run_observe(step(observed=f1), f2)
    assert updates["state"] == "ready" and [k for k, _ in events] == ["ready"]
    f3 = facts(stage="ready", head="a" * 40, pr_url="https://github.com/o/r/pull/1", ci="pending")
    updates, events = run_observe(step("ready", observed=f2), f3)
    assert updates["state"] == "published" and [k for k, _ in events] == ["pr"], "pending CI wakes nobody"
    f4 = {**f3, "ci": "passing"}
    assert [k for k, _ in run_observe(step("published", observed=f3), f4)[1]] == ["ci"]
    f5 = {**f4, "pr_state": "merged"}
    assert [k for k, _ in run_observe(step("published", observed=f4), f5)[1]] == ["merged"]


def test_stopped_and_gone():
    busy = facts("busy", stage="implement")
    free = facts("free", stage="implement")
    assert [k for k, _ in run_observe(step(observed=busy), free)[1]] == ["stopped"]
    assert (
        run_observe(
            step(observed=busy),
            free,
        )[1]
        and not observe(step(observed=busy), free, run_identity=ID, now=1, spawned_at=0, create_error=None, open_question=True)[1]
    ), "a worker that asked and ended its turn did what it was told"
    gone = worker_facts(None, {"stage": "implement"})
    assert [k for k, _ in run_observe(step(observed=free), gone)[1]] == ["gone"]


def test_a_stranger_wearing_the_name_reads_as_gone():
    stranger = worker_facts({"live": True, "state": "free", "lineage": {"id": "x", "parent_id": ID}}, {})
    updates, events = run_observe(step(observed=facts("free")), stranger)
    assert [k for k, _ in events] == ["gone"] and updates["observed"]["worker_live"] is False


# ── the wake ────────────────────────────────────────────────────────────────


def test_one_coalesced_wake_only_when_the_lead_pane_is_safe(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1", "S2"))
    for sid in ("S1", "S2"):
        ok(service.handle("spawn", {"step": sid}, lead))
        worker_appears(service, fake, lead, sid, run_id)
    ok(service.handle("status", {}, lead))
    fake.typed.clear()
    lead_row = next(r for r in fake.rows if r["session"] == lead)
    lead_row["state"] = "busy"
    for sid in ("S1", "S2"):
        publish(fake, service.runs.step(run_id, sid)["branch"])
    service.tick()
    assert fake.typed == [], "the lead is working: nothing is typed"
    lead_row["state"] = "free"
    fake.panes[lead] = CLAUDE_BOX.replace("❯  ", "❯ half a sentence")
    service.tick()
    assert fake.typed == [], "a draft in the box holds the wake"
    fake.panes[lead] = CLAUDE_BOX
    service.tick()
    ((session, line),) = fake.typed
    assert session == lead and line.startswith("<rack-wake") and "S1 ready" in line and "S2 ready" in line
    service.tick()
    assert len(fake.typed) == 1, "each event wakes once"


def test_no_wake_for_events_the_lead_already_read(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker_appears(service, fake, lead, "S1", run_id)
    fake.typed.clear()
    next(r for r in fake.rows if r["session"] == lead)["state"] = "busy"
    publish(fake, service.runs.step(run_id, "S1")["branch"])
    service.tick()
    ok(service.handle("status", {}, lead))  # it ran status mid-turn and saw them
    next(r for r in fake.rows if r["session"] == lead)["state"] = "free"
    service.tick()
    assert fake.typed == []


def test_observed_facts_survive_a_restart(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker_appears(service, fake, lead, "S1", run_id)
    publish(fake, service.runs.step(run_id, "S1")["branch"])
    service.tick()
    before = len(service.runs.history(run_id, 500))
    rebuilt, _, _ = build(tmp_path, clock)  # same rack.sqlite, a new service
    rebuilt.bridge = service.bridge
    rebuilt.tick()
    assert len(rebuilt.runs.history(run_id, 500)) == before, "no event replayed after a restart"


# ── never started: `started` comes from a fact, never from `fresh` being false ──


def row_facts(state="free", *, fresh=False, prompted=False, brief_hold=None):
    """A worker row as `/snapshot` serves it: `fresh` and `prompted` only when true."""
    row = {"live": True, "state": state, "lineage": {"id": WORKER, "parent_id": ID}}
    if fresh:
        row["fresh"] = True
    if prompted:
        row["prompted"] = True
    return worker_facts(row, {}, brief_hold=brief_hold)


def walk(timeline, s=None):
    """Feed `(now, facts)` ticks through `observe` as the service would; the step and every event."""
    s = s or step()
    seen = []
    for now, f in timeline:
        updates, events = observe(s, f, run_identity=ID, now=now, spawned_at=0.0, create_error=None, open_question=False)
        s = {**s, **updates}
        seen += events
    return s, seen


def test_a_worker_first_seen_before_its_session_start_still_never_starts():
    """The index shows the row `free` with `fresh` false before SessionStart lands: that is not a turn."""
    s, events = walk(
        [
            (10.0, row_facts()),  # first sight, from the index
            (15.0, row_facts(fresh=True)),  # SessionStart lands
            (10.0 + NEVER_STARTED_SECONDS - 1, row_facts(fresh=True)),
            (135.0, row_facts(fresh=True)),  # idle 125 s
            (140.0, row_facts(fresh=True)),
            (9999.0, row_facts()),
        ]
    )
    assert events == [("never_started", {})], "exactly once"
    assert s["observed"]["started"] is False and s["observed"]["never_started"] is True


def test_a_worker_whose_session_start_never_comes_still_never_starts():
    """A rack whose Claude hooks predate the command relay never hears SessionStart: `fresh` is never set,
    and the row reads `free` with `fresh` false for good. Idle and unprompted is still not started."""
    s, events = walk([(10.0, row_facts()), (60.0, row_facts()), (135.0, row_facts()), (9999.0, row_facts())])
    assert events == [("never_started", {})], "exactly once, with no SessionStart at all"
    # And its first prompt, which the http relay always delivered, is what starts it.
    s, events = walk([(10.0, row_facts()), (15.0, row_facts(prompted=True)), (9999.0, row_facts(prompted=True))])
    assert events == [] and s["observed"]["started"] is True


def test_a_fast_turn_between_ticks_is_started_with_no_event():
    """The turn began and ended between two ticks: the row reads `free`, and `prompted` says it ran."""
    s, events = walk([(10.0, row_facts(fresh=True)), (15.0, row_facts(prompted=True)), (9999.0, row_facts(prompted=True))])
    assert events == [] and s["observed"]["started"] is True


def test_a_started_worker_raises_no_alarm_after_a_restart_forgets_prompted():
    s, events = walk([(10.0, row_facts(fresh=True)), (15.0, row_facts("busy", prompted=True)), (20.0, row_facts(prompted=True))])
    assert s["observed"]["started"] is True
    # A restarted bridge knows neither `prompted` nor `fresh`: the persisted `started` holds.
    _, after = walk([(9999.0, row_facts())], s)
    assert after == []


def test_a_started_worker_raises_no_alarm_across_a_service_restart(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    session = worker_appears(service, fake, lead, "S1", run_id)
    row = next(r for r in fake.rows if r["session"] == session)
    row.update(state="busy", prompted=True)
    service.tick()
    row["state"] = "free"
    service.tick()
    rebuilt, _, _ = build(tmp_path, clock)  # same rack.sqlite, a new service
    rebuilt.bridge = service.bridge
    row.pop("prompted")  # the new bridge's StatusStore never saw the turn
    clock.now += NEVER_STARTED_SECONDS * 10
    rebuilt.tick()
    assert "never_started" not in [e["kind"] for e in rebuilt.runs.history(run_id, 500)]


@pytest.mark.parametrize("hold", [UNSUBMITTED, TYPED_UNSEEN])
def test_a_brief_left_typed_fires_whatever_started_says_and_names_the_hold(hold):
    """A step `started` latched by an older bridge still hears that its brief never left the input."""
    s = step(observed={**row_facts(), "started": True, "seen_at": 10.0, "never_started": False})
    _, events = walk([(10.0 + NEVER_STARTED_SECONDS - 1, row_facts(brief_hold=hold))], s)
    assert events == [], "not before the grace period"
    s, events = walk([(11.0 + NEVER_STARTED_SECONDS, row_facts(brief_hold=hold)), (9999.0, row_facts(brief_hold=hold))], s)
    assert events == [("never_started", {"hold": hold})], "once, with the typist's hold"


def test_a_brief_held_for_another_reason_is_not_a_typed_brief():
    s = step(observed={**row_facts(), "started": True, "seen_at": 10.0, "never_started": False})
    assert walk([(9999.0, row_facts(brief_hold="a draft is in the input box"))], s)[1] == []


def test_status_says_the_brief_is_typed_not_submitted_never_working_free(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    session = ok(service.handle("spawn", {"step": "S1"}, lead))["session"]

    def send(name, cli, text):  # S3's shape: the keys land, the Enter goes in with the paste
        fake.typed.append((name, text))
        return UNSUBMITTED if name == session else None

    service.typist._send = send
    worker_appears(service, fake, lead, "S1", run_id)
    assert [name for name, _ in fake.typed if name == session], "the typist typed the brief"
    assert service.typist.pending(session)[0]["hold"] == UNSUBMITTED
    clock.now += NEVER_STARTED_SECONDS + 5
    service.tick()
    (event,) = [e for e in service.runs.history(run_id, 500) if e["kind"] == "never_started"]
    assert event["step_id"] == "S1"
    (line,) = [text for name, text in fake.typed if name == lead and text.startswith("<rack-wake")]
    assert "S1's brief is typed, not submitted" in line
    (step_line,) = [ln for ln in ok(service.handle("status", {}, lead))["text"].splitlines() if ln.lstrip().startswith("S1 ")]
    assert "brief typed, not submitted" in step_line
    assert "working" not in step_line and " free " not in step_line, step_line


# ── the lost wake: a lead whose box is titled (LEAD plan "Keep a LEAD run moving overnight", step 1.1) ──
# Every boundary of one wake, replayed with fake time: the events are written, `unwoken` selects them, the
# lineage lookup finds the lead, its row is free, and then `try_now` holds because the box's top rule carries
# the session's name (tests/test_pane_typist.py § a named session titles its box owns the measured shape).
# `_wake` returns False on that hold without a log line, an event or a push, so the events stay unwoken and
# the lead hears nothing until it runs `lead status` on its own. The expected receipt is the one wake line,
# typed and entered; the lead's `UserPromptSubmit` hook then carries its `<rack-wake run=…` marker.

TITLED_LEAD_BOX = (
    "\x1b[38;5;244m────────────────\x1b[39m \x1b[38;5;244mlead\x1b[39m \x1b[38;5;244mrun\x1b[39m \x1b[38;5;244m─\n"
    "\x1b[39m❯\xa0\n\x1b[38;5;244m────────────────\n"
)


def _titled_lead_with_a_question_and_two_ready(tmp_path, logs):
    service, fake, clock = build(tmp_path)
    service.bridge.log = logs.append
    lead, run_id = launch_and_start(service, fake, steps=("S1", "S2"))
    workers = {}
    for sid in ("S1", "S2"):
        ok(service.handle("spawn", {"step": sid}, lead))
        workers[sid] = worker_appears(service, fake, lead, sid, run_id)
    ok(service.handle("status", {}, lead))
    fake.typed.clear()
    fake.panes[lead] = TITLED_LEAD_BOX
    next(r for r in fake.rows if r["session"] == lead)["state"] = "free"
    ok(service.handle("ask", {"text": "404 or 410?", "blocking": True}, workers["S1"]))
    for sid in ("S1", "S2"):
        worker = fake.worktree.worker(service.runs.step(run_id, sid)["branch"])
        worker.update(stage="ready", head=H1)  # ready, no PR yet: one `ready` event each
        fake.git.tips[worker["branch"]] = H1
    return service, fake, clock, lead, run_id


def test_a_titled_lead_box_holds_its_wake_at_try_now_and_says_nothing(tmp_path):
    logs = []
    service, fake, clock, lead, run_id = _titled_lead_with_a_question_and_two_ready(tmp_path, logs)
    service.tick()
    unwoken = service.runs.unwoken(run_id)
    assert [(e["kind"], e["step_id"]) for e in unwoken] == [("asked", "S1"), ("ready", "S1"), ("ready", "S2")]
    live = service._live()
    assert service._lead_row(service.runs.run(run_id), live)["session"] == lead, "the lineage lookup finds the lead"
    assert live[lead]["state"] == "free"
    hold = service.typist.try_now(lead, "claude", "free", "<rack-wake/> probe")
    assert hold == "no Claude input box in the pane", "the first lost transition"
    for _ in range(11 * 60):  # eleven hours of ticks a minute apart
        clock.now += 60
        service.tick()
    assert fake.typed == [] and [e["id"] for e in service.runs.unwoken(run_id)] == [e["id"] for e in unwoken]
    assert not any("wake" in line for line in logs) and fake.pushes == [], "the hold is silent"


@pytest.mark.xfail(strict=True, reason="a titled top rule reads as no input box (LEAD plan step 1.1)")
def test_a_titled_lead_box_gets_its_one_wake(tmp_path):
    service, fake, _, lead, run_id = _titled_lead_with_a_question_and_two_ready(tmp_path, [])
    service.tick()
    ((session, line),) = fake.typed
    assert session == lead and line.startswith(f'<rack-wake run="{run_id}" n="3"/>')
    assert service.runs.unwoken(run_id) == []
