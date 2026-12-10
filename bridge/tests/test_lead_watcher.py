"""The zero-token watcher (lead/watcher.py) and the wake: events on transitions only, nothing for a
busy worker or a pending check, persisted facts across a restart, one coalesced line per wake, and a
worker that never started told to its lead."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from lead_fakes import CLAUDE_BOX, H1, build, worker_appears, launch_and_start, ok, publish

from tldrack.lead.watcher import IDLE_SETTLE_SECONDS, NEVER_STARTED_SECONDS, SPAWN_GRACE_SECONDS, worker_facts, observe
from tldrack.pane_typist import TYPED_UNSEEN, UNSUBMITTED, PaneTypist, plain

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
    idle, events = walk([(100.0, busy), (105.0, free), (105.0 + IDLE_SETTLE_SECONDS, free)])
    assert [k for k, _ in events] == ["stopped"], "once free has held the settle (§ LIVE CHILDREN)"
    assert not walk_asked([(100.0, busy), (105.0, free), (9999.0, free)])[1], (
        "a worker that asked and ended its turn did what it was told"
    )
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
    assert "never_started" not in [k for k, _ in after]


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


# ── the lost wake: a lead whose box is titled (LEAD plan "Keep a LEAD run moving overnight", steps 1.1 and 1.3) ──
# 1.1 replayed one wake with fake time: the events were written, `unwoken` selected them, the lineage lookup
# found the lead, its row was free, and then `try_now` held every tick because the box's top rule carried the
# session's name (tests/test_pane_typist.py § a named session titles its box owns the measured shape), and
# `_wake` returned without a word for 11 hours. The wake is now a queued line with a receipt (lead/service.py §
# THE WAKE); these drive it through the typist's OWN tmux path, against a pane that behaves as the resumed lead's.

LEAD_TITLE = "\x1b[38;5;244m────────────────\x1b[39m \x1b[38;5;244mlead\x1b[39m \x1b[38;5;244mrun\x1b[39m \x1b[38;5;244m─"
LEAD_RULE = "\x1b[38;5;244m────────────────"
TITLED_LEAD_BOX = f"{LEAD_TITLE}\n\x1b[39m❯\xa0\n{LEAD_RULE}\n"
#: Claude's permission dialog where the input box was: no box, so nothing is typed and no Enter can answer it.
APPROVAL = (
    f"{LEAD_RULE}\n Bash command\n\n   rm -rf build\n\n Do you want to proceed?\n"
    " ❯ 1. Yes\n   2. No, and tell Claude what to do differently (esc)\n"
)


class TitledLead:
    """The resumed lead's pane as 1.1 measured it, its name in the box's top rule. Keys land in the box; an Enter
    sends what the box holds, and the `UserPromptSubmit` hook that follows reaches the typist as main.py hands it
    on (`note_prompt`): at once, or kept in `hooks` while `hook_later` is set. `deaf` drops Enters (a TUI that
    never took one); `screen` set by a test replaces the box (a dialog, an operator's draft)."""

    def __init__(self, session: str) -> None:
        self.session = session
        self.note_prompt = None  # the live typist's, bound by `real_typist`
        self.draft = ""
        self.screen: str | None = None
        self.keys: list[str] = []
        self.enters = 0
        self.sent: list[str] = []
        self.hooks: list[str] = []
        self.hook_later = False
        self.deaf = False

    def run(self, argv: list[str]) -> bool:
        if argv[argv.index("-t") + 1] != f"={self.session}:":
            return True
        if "-l" in argv:
            self.keys.append(argv[-1])
            self.draft += argv[-1]
        elif argv[-1] == "Enter":
            self.enters += 1
            if self.screen is None and not self.deaf:
                self.take_enter()
        return True

    def take_enter(self) -> None:
        """The box's line is sent: by an Enter that lands now, or one the TUI was behind on."""
        if not self.draft:
            return
        prompt, self.draft = self.draft, ""
        self.sent.append(prompt)
        self.hooks.append(prompt)
        if not self.hook_later:
            self.deliver()

    def capture(self, session: str) -> str | None:
        if session != self.session:
            return None
        return self.screen if self.screen is not None else TITLED_LEAD_BOX.replace("❯\xa0", f"❯\xa0{self.draft}")

    def deliver(self) -> None:
        while self.hooks:
            self.note_prompt(self.session, self.hooks.pop(0))


def real_typist(service, clock, tui: TitledLead, logs: list[str]) -> None:
    """Swap the fakes' instant `send` for the typist's own tmux path, on the same rack.sqlite: what a bridge
    (or a bridge after a restart) runs."""
    service.typist = PaneTypist(
        service.runs.db, capture=tui.capture, run=tui.run, clock=clock, sleep=lambda _s: None, log=logs.append
    )
    tui.note_prompt = service.typist.note_prompt


def _titled_lead_with_a_question_and_two_ready(tmp_path, logs, *, real=True):
    service, fake, clock = build(tmp_path)
    service.bridge.log = logs.append
    lead, run_id = launch_and_start(service, fake, steps=("S1", "S2"))
    workers = {}
    for sid in ("S1", "S2"):
        ok(service.handle("spawn", {"step": sid}, lead))
        workers[sid] = worker_appears(service, fake, lead, sid, run_id)
    ok(service.handle("status", {}, lead))
    fake.typed.clear()
    tui = TitledLead(lead)
    if real:
        real_typist(service, clock, tui, logs)
    fake.panes[lead] = TITLED_LEAD_BOX
    next(r for r in fake.rows if r["session"] == lead)["state"] = "free"
    ok(service.handle("ask", {"text": "404 or 410?", "blocking": True}, workers["S1"]))
    for sid in ("S1", "S2"):
        ready(service, fake, run_id, sid)
    return service, fake, clock, lead, run_id, tui


def ready(service, fake, run_id, sid):
    worker = fake.worktree.worker(service.runs.step(run_id, sid)["branch"])
    worker.update(stage="ready", head=H1)  # ready, no PR yet: one `ready` event
    fake.git.tips[worker["branch"]] = H1


def wake_lines(service, run_id):
    """Every wake line the run's events were ever covered by, with its trail (the receipts)."""
    with service.runs.db.read() as conn:
        ids = {
            r[0]
            for r in conn.execute("SELECT DISTINCT wake_id FROM lead_events WHERE run_id = ? AND wake_id IS NOT NULL", (run_id,))
        }
    return [service.typist.lines(ids)[i] for i in sorted(ids)]


def test_a_titled_lead_hears_a_question_and_two_ready_once_with_a_hook_receipt(tmp_path):
    logs = []
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, logs)
    service.tick()
    (keys,) = tui.keys
    assert keys.startswith(f'<rack-wake run="{run_id}" n="3"/>') and "S1 asked" in keys and "S2 ready" in keys
    assert tui.enters == 1 and tui.sent == [keys], "typed once, entered once, on the sighting"
    assert service.runs.unwoken(run_id) == []
    (line,) = wake_lines(service, run_id)
    assert line["receipt"] == "hook" and line["typed_at"] and line["entered_at"] and line["delivered_at"] == clock.now
    assert any(f"wake T-{line['id']} for {run_id} reached {lead} (3 events, by hook)" in entry for entry in logs)
    for _ in range(11 * 60):  # the night 1.1 measured: nothing more is typed, nothing is said
        clock.now += 60
        service.tick()
    assert tui.keys == [keys] and tui.enters == 1 and fake.pushes == []


def test_the_fakes_instant_sender_still_wakes_a_titled_lead_once(tmp_path):
    service, fake, _, lead, run_id, _ = _titled_lead_with_a_question_and_two_ready(tmp_path, [], real=False)
    service.tick()
    ((session, line),) = fake.typed
    assert session == lead and line.startswith(f'<rack-wake run="{run_id}" n="3"/>')
    assert service.runs.unwoken(run_id) == [] and [w["receipt"] for w in wake_lines(service, run_id)] == ["sent"]


def test_an_event_arriving_with_the_acknowledgment_is_never_acknowledged_by_it(tmp_path):
    logs = []
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, logs)
    tui.deaf = True  # the keys go in; the Enters never take: an uncertain Enter
    service.tick()
    (first,) = wake_lines(service, run_id)
    assert first["typed_at"] and first["entered_at"] and first["delivered_at"] is None
    assert len(service.runs.unwoken(run_id)) == 3, "an uncertain Enter wakes nobody"
    tui.deaf, tui.screen = False, "\x1b[2J"  # the TUI repaints: no box to read, nothing to press
    ok(
        service.handle(
            "ask",
            {"text": "and the redirect?", "blocking": False, "assume": "301"},
            service.runs.step(run_id, "S2")["worker_session"],
        )
    )
    service.tick()
    lines = wake_lines(service, run_id)
    assert [w["id"] for w in lines][0] == first["id"] and len(lines) == 2, "the new event waits in a line of its own"
    assert len(tui.keys) == 1, "the line in the box is never replaced or typed again"
    # The Enter the lead's TUI was behind on lands at last, and its hook arrives while the newer event waits.
    tui.screen = None
    tui.take_enter()
    assert tui.sent == tui.keys
    service.tick()
    by_id = {w["id"]: w for w in wake_lines(service, run_id)}
    assert by_id[first["id"]]["receipt"] == "hook"
    (later,) = [w for w in by_id.values() if w["id"] != first["id"]]
    assert later["delivered_at"] is not None and later["text"].startswith(f'<rack-wake run="{run_id}" n="1"/>')
    assert [k[:40] for k in tui.keys] == [first["text"][:40], later["text"][:40]], "each line typed once"
    assert service.runs.unwoken(run_id) == []
    woken = {e["kind"]: e["woken_at"] for e in service.runs.history(run_id, 50) if e.get("wake_id") == first["id"]}
    assert set(woken) == {"asked", "ready"} and all(woken.values())


def test_a_restart_after_typing_and_before_confirmation_never_types_the_wake_again(tmp_path):
    logs = []
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, logs)
    tui.deaf = True
    service.tick()
    assert len(tui.keys) == 1 and service.runs.unwoken(run_id)
    rebuilt, _, _ = build(tmp_path, clock)  # the bridge restarts: same rack.sqlite, nothing in memory
    rebuilt.bridge = service.bridge
    real_typist(rebuilt, clock, tui, logs)
    tui.deaf = False  # the TUI caught up and still shows our line: the next Enter is safe
    rebuilt.tick()
    assert len(tui.keys) == 1 and tui.sent == tui.keys, "entered on the sighting, never typed again"
    assert [w["receipt"] for w in wake_lines(rebuilt, run_id)] == ["hook"] and rebuilt.runs.unwoken(run_id) == []


def test_after_a_restart_an_empty_box_behind_our_enter_proves_the_wake(tmp_path):
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, [])
    tui.hook_later = True  # it was sent; the hook is lost with the bridge that went down
    tui.screen = None
    real_capture = tui.capture
    tui.capture = lambda s: real_capture(s).replace("❯\xa0", "❯\xa0") if s else None
    service.tick()
    assert tui.sent and service.runs.unwoken(run_id) == [], "the empty box after our Enter is the proof here"
    assert [w["receipt"] for w in wake_lines(service, run_id)] == ["screen"]


def test_a_draft_holds_the_wake_and_is_said_once_then_the_wake_lands(tmp_path):
    logs = []
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, logs)
    tui.draft = "half a sentence of the operator's"
    service.tick()
    assert tui.keys == [] and len(service.runs.unwoken(run_id)) == 3
    (line,) = wake_lines(service, run_id)
    assert line["last_hold"] == "a draft is in the input box" and line["held_at"] == clock.now
    for _ in range(40):
        clock.now += 60
        service.tick()
    assert tui.keys == [] and len(fake.pushes) == 1, "said once, never once a tick"
    title, body = fake.pushes[0]
    assert title == "LEAD wake held" and lead in body and "a draft is in the input box" in body
    assert "404 or 410" not in body, "a pointer, never the payload"
    assert sum("has not heard" in entry for entry in logs) == 1
    tui.draft = ""
    service.tick()
    assert len(tui.keys) == 1 and service.runs.unwoken(run_id) == []


def test_an_approval_screen_takes_no_keys_and_no_enter(tmp_path):
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, [])
    tui.screen = APPROVAL
    row = next(r for r in fake.rows if r["session"] == lead)
    service.tick()  # a stale `free` row over the dialog
    assert tui.keys == [] and tui.enters == 0
    row["state"] = "attention"
    for _ in range(30):
        clock.now += 60
        service.tick()
    assert tui.keys == [] and tui.enters == 0 and fake.pushes == [], "the notifier owns a lead waiting on a prompt"
    tui.screen, row["state"] = None, "free"
    service.tick()
    assert len(tui.keys) == 1 and tui.enters == 1 and service.runs.unwoken(run_id) == []


def test_a_wake_waits_for_a_resumed_lead_and_follows_it_to_its_new_session(tmp_path):
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, [])
    tui.deaf = True
    service.tick()  # typed into the old lead's box, never entered
    (old,) = wake_lines(service, run_id)
    fake.drop(lead)  # the lead dies
    for _ in range(3):
        clock.now += 60
        service.tick()
    assert len(service.runs.unwoken(run_id)) == 3, "nobody leads: the events wait"
    resumed = ok(service.handle("launch", {"profile": "a", "resume": run_id}, None))["session"]
    fresh = TitledLead(resumed)
    real_typist(service, clock, fresh, [])
    service.tick()
    assert service.typist.lines([old["id"]])[old["id"]]["dropped"] == "the lead moved to another session"
    (line,) = wake_lines(service, run_id)
    assert line["session"] == resumed and line["receipt"] == "hook"
    assert len(fresh.keys) == 1 and fresh.keys[0].startswith(f'<rack-wake run="{run_id}" n="3"/>')
    assert service.runs.unwoken(run_id) == []


def test_events_lead_status_already_showed_retire_their_untyped_wake(tmp_path):
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, [])
    next(r for r in fake.rows if r["session"] == lead)["state"] = "busy"
    service.tick()
    (line,) = wake_lines(service, run_id)
    ok(service.handle("status", {}, lead))  # mid-turn, it read them itself
    next(r for r in fake.rows if r["session"] == lead)["state"] = "free"
    service.tick()
    assert tui.keys == [] and service.typist.lines([line["id"]])[line["id"]]["dropped"] == "read in lead status"


def test_new_events_join_a_wake_nobody_has_typed_yet(tmp_path):
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, [])
    row = next(r for r in fake.rows if r["session"] == lead)
    row["state"] = "busy"
    service.tick()
    (first,) = wake_lines(service, run_id)
    ok(
        service.handle(
            "ask",
            {"text": "and the redirect?", "blocking": False, "assume": "301"},
            service.runs.step(run_id, "S2")["worker_session"],
        )
    )
    service.tick()
    row["state"] = "free"
    service.tick()
    (keys,) = tui.keys
    assert keys.startswith(f'<rack-wake run="{run_id}" n="4"/>'), "one line for all four"
    assert service.typist.lines([first["id"]])[first["id"]]["dropped"].startswith("superseded")
    assert service.runs.unwoken(run_id) == []


# ── the same wake into a real pane: tmux, its keys and its escape sequences ───
# What the fakes above cannot show: that a terminal really draws the titled box the way `capture-pane -e` reads
# it, that `send-keys -l` puts the wake in it and one Enter sends it. The pane runs `RESUMED_LEAD`, a stand-in for
# a resumed Claude lead (its history above, its name in the box's top rule): it spends no turn on any account.
# Its submit is written where main.py's `/hook` would read a `UserPromptSubmit`, and handed to the typist the
# way main.py hands it (`note_prompt`). A private tmux server under the test's own directory: never the
# operator's. Skipped where tmux is not installed.

RESUMED_LEAD = r"""
import codecs, json, os, sys, termios, tty
receipts, title = sys.argv[1], sys.argv[2]
GREY, RESET, WIDTH = "\x1b[38;5;244m", "\x1b[39m", 96
draft = ""
def draw():
    rows = [draft[i:i + WIDTH] for i in range(0, len(draft), WIDTH)] or [""]
    out = ["\x1b[H\x1b[2J", "⏺ Resumed. S1 and S2 are working; waiting on the run.\r\n\r\n"]
    out.append(f"{GREY}{'─' * 16}{RESET} {GREY}{title}{RESET} {GREY}─{RESET}\r\n")
    out.append(f"{RESET}❯\xa0{rows[0]}\r\n" + "".join(f"  {row}\r\n" for row in rows[1:]))
    out.append(f"{GREY}{'─' * 16}{RESET}\r\n  {GREY}83% left · wk 28%{RESET}\r\n")
    sys.stdout.write("".join(out)); sys.stdout.flush()
tty.setraw(0)
decode = codecs.getincrementaldecoder("utf-8")()
draw()
while True:
    for ch in decode.decode(os.read(0, 4096)):
        if ch == "\r":
            if draft:
                with open(receipts, "a") as sink:
                    sink.write(json.dumps({"prompt": draft}) + "\n")
            draft = ""
        elif ch == "\x03":
            sys.exit(0)
        elif ch >= " ":
            draft += ch
    draw()
"""


@pytest.fixture
def tmux_pane(tmp_path):
    """`(start, run, capture)` against a tmux server of the test's own; the server is killed after."""
    tmux = shutil.which("tmux")
    if tmux is None:
        pytest.skip("tmux is not installed")
    # A socket path past ~100 bytes is refused (macOS), and pytest's directories are longer: a short one of its own.
    short = tempfile.mkdtemp(prefix="vc-tmux-", dir="/tmp" if os.path.isdir("/tmp") else None)
    sock = os.path.join(short, "s")
    env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}

    def run(argv: list[str]) -> bool:
        return subprocess.run([tmux, "-S", sock, *argv[1:]], env=env, capture_output=True, timeout=5).returncode == 0

    def capture(session: str) -> str | None:
        done = subprocess.run(
            [tmux, "-S", sock, "capture-pane", "-p", "-e", "-t", f"={session}:"],
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
        )
        return done.stdout if done.returncode == 0 else None

    def start(session: str, receipts: Path, title: str) -> None:
        script = tmp_path / "resumed_lead.py"
        script.write_text(RESUMED_LEAD)
        argv = [
            "tmux",
            "new-session",
            "-d",
            "-x",
            "120",
            "-y",
            "30",
            "-s",
            session,
            sys.executable,
            str(script),
            str(receipts),
            title,
        ]
        assert run(argv), "tmux would not start the pane"
        deadline = time.monotonic() + 10
        while "❯" not in (capture(session) or ""):
            assert time.monotonic() < deadline, "the pane never drew its box"
            time.sleep(0.05)

    try:
        yield start, run, capture
    finally:
        subprocess.run([tmux, "-S", sock, "kill-server"], env=env, capture_output=True, timeout=5)
        shutil.rmtree(short, ignore_errors=True)


def test_a_real_titled_pane_takes_its_wake_once_with_a_hook_receipt(tmp_path, tmux_pane):
    start, run, capture = tmux_pane
    logs = []
    service, fake, clock, lead, run_id, _ = _titled_lead_with_a_question_and_two_ready(tmp_path, logs, real=False)
    receipts = tmp_path / "prompts.jsonl"
    start(lead, receipts, "lead run")
    assert plain(capture(lead)).splitlines()[2] == "──────────────── lead run ─", "a titled box, as 1.1 measured it"
    hooked: list[str] = []

    def hook_relay(seconds: float) -> None:
        """Between the typist's looks: each prompt the pane submitted reaches the typist as main.py's `/hook` hands it."""
        time.sleep(min(seconds, 0.1))
        lines = receipts.read_text().splitlines() if receipts.exists() else []
        for line in lines[len(hooked) :]:
            hooked.append(json.loads(line)["prompt"])
            service.typist.note_prompt(lead, hooked[-1])

    service.typist = PaneTypist(service.runs.db, capture=capture, run=run, clock=clock, sleep=hook_relay, log=logs.append)
    service.tick()
    (prompt,) = hooked
    assert prompt.startswith(f'<rack-wake run="{run_id}" n="3"/>') and "S2 ready" in prompt
    (line,) = wake_lines(service, run_id)
    assert line["receipt"] == "hook" and line["typed_at"] and line["entered_at"]
    assert service.runs.unwoken(run_id) == []
    for _ in range(3):
        clock.now += 60
        service.tick()
    assert len(receipts.read_text().splitlines()) == 1, "one submission, never a second"


# ── live children: a worker waiting on a background job is working (watcher.py § LIVE CHILDREN) ──


def walk_asked(timeline, s=None):
    """`walk`, with the step's question to its lead open the whole time."""
    s = s or step()
    seen = []
    for now, f in timeline:
        updates, events = observe(s, f, run_identity=ID, now=now, spawned_at=0.0, create_error=None, open_question=True)
        s = {**s, **updates}
        seen += events
    return s, seen


def kinds(events):
    return [k for k, _ in events]


def test_a_worker_waiting_on_background_children_never_stops_until_the_last_one_ends():
    """busy → free with two live children, one completes, the bridge restarts, the last completes: one
    `stopped`, and only once the worker has read free for the settle after Claude took the result."""
    v = "validate"
    s, events = walk(
        [
            (100.0, facts("busy", stage=v)),  # the turn launches two test runs
            (105.0, facts("free", stage=v)),  # a Stop's `free` before the arbiter's upgrade
            (110.0, facts("background", stage=v)),  # two children
            (115.0, facts("free", stage=v)),  # the runner restarts one between two reads
            (120.0, facts("background", stage=v)),  # one child finished, one still live
            (300.0, facts("background", stage=v)),
            (305.0, facts("unknown", stage=v)),  # a bridge restart: the new StatusStore knows nothing yet
            (310.0, facts("free", stage=v)),  # its first verdict, before the first counted tick
            (315.0, facts("background", stage=v)),
            (900.0, facts("background", stage=v)),
        ]
    )
    assert events == [], "a worker waiting on a live background test produces zero stopped wakes"
    assert s["observed"]["active"] is True
    # The last child ends; Claude takes its result in a turn of its own, then goes quiet.
    s, events = walk(
        [
            (905.0, facts("free", stage=v)),
            (908.0, facts("busy", stage=v)),
            (915.0, facts("free", stage=v)),
            (915.0 + IDLE_SETTLE_SECONDS - 1, facts("free", stage=v)),
        ],
        s,
    )
    assert events == [], "free shorter than the settle is not idle"
    s, events = walk([(915.0 + IDLE_SETTLE_SECONDS, facts("free", stage=v))], s)
    assert kinds(events) == ["stopped"]
    _, events = walk([(9999.0, facts("free", stage=v))], s)
    assert events == [], "once"


def test_a_genuinely_stopped_worker_still_wakes_its_lead_once():
    s, events = walk(
        [
            (100.0, facts("busy", stage="implement")),
            (105.0, facts("free", stage="implement")),
            (200.0, facts("free", stage="implement")),
        ]
    )
    assert kinds(events) == ["stopped"] and s["observed"]["active"] is False
    # Back to work, and quiet again: a new latch, a new `stopped`.
    _, events = walk(
        [
            (300.0, facts("busy", stage="implement")),
            (305.0, facts("free", stage="implement")),
            (400.0, facts("free", stage="implement")),
        ],
        s,
    )
    assert kinds(events) == ["stopped"]


def test_a_prompt_on_screen_restarts_the_wait():
    """A permission prompt is not idle: `attention` after a free sample never lets the settle run out."""
    _, events = walk(
        [
            (100.0, facts("background")),
            (105.0, facts("free")),
            (110.0, facts("attention")),
            (105.0 + IDLE_SETTLE_SECONDS + 1, facts("attention")),
        ]
    )
    assert events == []


@pytest.mark.parametrize(
    "last",
    [
        {"stage": "ready", "head": "a" * 40},  # it reported ready
        {"stage": "blocked", "note": "needs a key"},  # it reported blocked
    ],
)
def test_a_worker_that_reported_after_its_children_ended_is_not_stopped(last):
    s, events = walk(
        [
            (100.0, facts("busy", stage="validate")),
            (105.0, facts("background", stage="validate")),
            (150.0, facts("busy", **last)),
            (155.0, facts("free", **last)),
            (9999.0, facts("free", **last)),
        ]
    )
    assert "stopped" not in kinds(events)
    assert s["observed"]["active"] is False, "the report consumed the latch"


def test_a_worker_with_an_open_question_after_its_children_ended_is_not_stopped():
    s, events = walk_asked(
        [
            (100.0, facts("busy", stage="validate")),
            (105.0, facts("background", stage="validate")),
            (150.0, facts("free", stage="validate")),
            (9999.0, facts("free", stage="validate")),
        ]
    )
    assert events == [] and s["observed"]["active"] is False, "the question consumed the latch"


def test_a_progress_stage_is_not_a_report():
    _, events = walk(
        [
            (100.0, facts("busy", stage="research")),
            (105.0, facts("free", stage="validate")),
            (200.0, facts("free", stage="validate")),
        ]
    )
    assert kinds(events) == ["stopped"]


def test_the_latch_is_the_workers_lineage_not_the_name():
    """A respawn under the same session name never inherits the last worker's latch."""
    s, _ = walk([(100.0, facts("background"))])
    other = "33333333-3333-4333-8333-333333333333"
    stranger_row = {"live": True, "state": "free", "lineage": {"id": other, "parent_id": ID}}
    s = {**s, "worker_lineage": other}
    s, events = walk([(105.0, worker_facts(stranger_row, {})), (9999.0, worker_facts(stranger_row, {}))], s)
    assert events == [] and s["observed"]["active"] is False


def test_an_observed_row_from_before_the_latch_still_stops():
    """A step whose `observed` an older bridge wrote has no `active`: its busy row latches as before."""
    old = {k: v for k, v in facts("busy", stage="implement").items()}
    _, events = walk([(100.0, facts("free", stage="implement")), (200.0, facts("free", stage="implement"))], step(observed=old))
    assert kinds(events) == ["stopped"]


def test_a_worker_on_a_background_test_wakes_its_lead_once_across_a_service_restart(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    session = worker_appears(service, fake, lead, "S1", run_id)
    row = next(r for r in fake.rows if r["session"] == session)

    def tick(svc, state, seconds=5.0):
        row["state"] = state
        clock.now += seconds
        svc.tick()

    def stops(svc):
        return [e for e in svc.runs.history(run_id, 500) if e["kind"] == "stopped"]

    for state in ("busy", "free", "background", "free", "background"):
        tick(service, state)
    rebuilt, _, _ = build(tmp_path, clock)  # same rack.sqlite, a new service: nothing in memory
    rebuilt.bridge = service.bridge
    tick(rebuilt, "unknown")
    tick(rebuilt, "free")
    tick(rebuilt, "background", seconds=600.0)
    assert stops(rebuilt) == [], "zero stopped wakes while a background test runs"
    tick(rebuilt, "free")
    tick(rebuilt, "free", seconds=IDLE_SETTLE_SECONDS)
    tick(rebuilt, "free", seconds=600.0)
    assert len(stops(rebuilt)) == 1


# ── a tell while its worker spawns (lead/service.py § A TELL WHILE ITS WORKER SPAWNS) ─────────────────────


def restarted(service):
    """A new bridge on the same rack.sqlite: a fresh typist (nothing in memory) and a fresh service."""
    fake = service.fake
    typist = PaneTypist(
        service.typist.db,
        capture=lambda s: fake.panes.get(s),
        clock=service._clock,
        send=lambda s, cli, text: fake.typed.append((s, text)),
    )
    again = type(service)(
        runs=service.runs,
        inbox=service.inbox,
        typist=typist,
        gate=service.gate,
        bridge=service.bridge,
        run_root=service.run_root,
        routing_table=dict,
        clock=service._clock,
        keys=service.keys,
    )
    again.fake = fake
    return again


def told_to(fake, session):
    return [text for s, text in fake.typed if s == session]


def receipt_of(service, lead, tell):
    return ok(service.handle("receipt", {"tell": tell}, lead))["receipt"]


def undelivered(service, run_id):
    return [e["detail"] for e in service.runs.history(run_id, 400) if e["kind"] == "undelivered"]


def test_a_kept_note_sent_while_spawning_reaches_its_worker_after_its_brief_across_a_restart_and_a_day_busy(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    session = service.runs.step(run_id, "S1")["worker_session"]
    ordinary = ok(service.handle("tell", {"step": "S1", "text": "use 410"}, lead))
    kept = ok(service.handle("tell", {"step": "S1", "text": "review note: keep the 410", "keep": True}, lead))
    assert ordinary["outcome"] == kept["outcome"] == "queued" and kept["ahead"] == 2, "both wait behind the brief"
    assert fake.typed == []
    service = restarted(service)  # before the worker is proven: the binding is in the rows
    identity = worker_appears(service, fake, lead, "S1", run_id) and service.runs.step(run_id, "S1")["worker_lineage"]
    parent = service.runs.run(run_id)["lead_identity"]
    [brief] = told_to(fake, session)
    assert "tldrack lead brief" in brief, "the brief goes first"
    fake.row(session, identity, parent=parent, state="busy")
    clock.now += 21 * 60
    service.tick()
    assert receipt_of(service, lead, ordinary["id"])["dropped"] == "stale", "an ordinary tell still goes stale"
    assert [d["reason"] for d in undelivered(service, run_id)] == ["stale"]
    clock.now += 60 * 60 * 24  # and past the day-long age limit too
    service.tick()
    assert len(told_to(fake, session)) == 1 and receipt_of(service, lead, kept["id"])["now"] == "queued"
    waiting = receipt_of(service, lead, kept["id"])
    assert waiting["keep"] is True and waiting["hold"], "a kept tell says it is kept, and why it still waits"
    said = ok(service.handle("receipt", {"tell": kept["id"]}, lead))["text"]
    assert f"kept until delivered, waiting: {waiting['hold']}" in said
    [queued] = [ln for ln in ok(service.handle("status", {}, lead))["text"].splitlines() if kept["id"] + " " in ln]
    assert "(kept until delivered)" in queued and waiting["hold"] in queued
    fake.row(session, identity, parent=parent, state="free")
    for _ in range(3):
        service.tick()
    first, second, *more = told_to(fake, session)
    assert first == brief and second.endswith("review note: keep the 410") and more == [], "the brief, then the note, once"
    assert receipt_of(service, lead, kept["id"])["now"] == "delivered"
    assert {s for s, _ in fake.typed} == {session, lead}, "the worker its lead proved, and the lead's own wakes"


def test_a_stranger_wearing_the_name_gets_nothing_and_a_failed_spawn_refuses_its_tells(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    session = service.runs.step(run_id, "S1")["worker_session"]
    body = ok(service.handle("tell", {"step": "S1", "text": "review note", "keep": True}, lead))
    fake.row(session, WORKER)  # the name, on an agent the run's lead never started
    service.tick()
    assert fake.typed == [] and service.runs.step(run_id, "S1")["state"] == "spawning"
    clock.now += SPAWN_GRACE_SECONDS + 1
    service.tick()
    assert service.runs.step(run_id, "S1")["state"] == "failed"
    assert told_to(fake, session) == [] and service.typist.pending(session) == []
    now = receipt_of(service, lead, body["id"])
    assert now["now"] == "dropped" and now["dropped"].startswith("its worker's spawn failed")
    assert [d["queued"] for d in undelivered(service, run_id)] == [int(body["id"][2:])]
    [wake] = told_to(fake, service.runs.run(run_id)["lead_session"])
    assert f"S1 never got your tell {body['id']}: its worker's spawn failed" in wake, "its lead hears which tell went"
    status, refused = service.handle("tell", {"step": "S1", "text": "again"}, lead)
    assert status == 409 and refused["outcome"] == "refused" and "no live worker" in refused["reason"]


def test_a_new_spawn_refuses_the_tells_its_last_worker_never_got_and_binds_the_next_ones(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    session = worker_appears(service, fake, lead, "S1", run_id)
    first = service.runs.step(run_id, "S1")["worker_lineage"]
    parent = service.runs.run(run_id)["lead_identity"]
    fake.row(session, first, parent=parent, state="busy")
    old = ok(service.handle("tell", {"step": "S1", "text": "for the old worker", "keep": True}, lead))
    fake.drop(session)
    service.tick()
    spawned = ok(service.handle("spawn", {"step": "S1", "follow_up": True}, lead))
    assert spawned["replaced"] == 1
    assert receipt_of(service, lead, old["id"])["dropped"] == "its worker was replaced by a new spawn"
    new = ok(service.handle("tell", {"step": "S1", "text": "for the new worker"}, lead))
    worker_appears(service, fake, lead, "S1", run_id)
    service.tick()
    texts = told_to(fake, session)
    assert not any("for the old worker" in t for t in texts)
    assert texts[-1].endswith("for the new worker") and sum("for the new worker" in t for t in texts) == 1
    assert receipt_of(service, lead, new["id"])["now"] == "delivered"


def test_a_tell_sent_mid_spawn_waits_for_the_brief_it_follows(tmp_path):
    import threading

    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    answers: list = []
    teller = threading.Thread(target=lambda: answers.append(service.handle("tell", {"step": "S1", "text": "note"}, lead)))
    create = fake.worktree.handle_post

    def slow_create(path, query, body):
        if path == "/create":
            teller.start()
            teller.join(0.3)
            assert teller.is_alive(), "the tell waits for the spawn's brief"
        return create(path, query, body)

    fake.worktree.handle_post = slow_create
    ok(service.handle("spawn", {"step": "S1"}, lead))
    teller.join(5)
    status, body = answers[0]
    assert status == 202 and body["outcome"] == "queued"
    brief, note = service.typist.pending()
    assert (brief["kind"], note["kind"]) == ("brief", "tell") and note["after"] == brief["id"]


def test_ending_the_run_refuses_what_still_waits_for_its_workers(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    body = ok(service.handle("tell", {"step": "S1", "text": "note", "keep": True}, lead))
    ok(service.handle("abandon", {"step": "S1", "reason": "plan changed"}, lead))
    ok(service.handle("end", {"report": "done"}, lead))
    assert service.typist.pending() == []
    assert service.typist.line(int(body["id"][2:]))["dropped"] == "the run ended"


def test_a_kept_tell_whose_step_closes_is_dropped_when_no_clock_would(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1", "S2"))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    session = worker_appears(service, fake, lead, "S1", run_id)
    lineage = service.runs.step(run_id, "S1")["worker_lineage"]
    fake.row(session, lineage, parent=service.runs.run(run_id)["lead_identity"], state="busy")
    body = ok(service.handle("tell", {"step": "S1", "text": "note", "keep": True}, lead))
    service.runs.update_step(run_id, "S1", state="abandoned")
    service.tick()
    assert service.typist.pending() == []
    assert receipt_of(service, lead, body["id"])["dropped"] == "its step is abandoned"


def during(fake, path, act):
    """Run `act()` while the worktree plugin is answering `path` (a spawn's `/create` or `/group-join`), then answer."""
    answer = fake.worktree.handle_post

    def wrapped(p, query, body):
        if p == path:
            act()
        return answer(p, query, body)

    fake.worktree.handle_post = wrapped


def in_thread(fn):
    import threading

    out: list = []
    thread = threading.Thread(target=lambda: out.append(fn()))
    thread.start()
    return thread, out


def test_a_tell_to_another_steps_worker_never_waits_for_a_spawn(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1", "S2"))
    ok(service.handle("spawn", {"step": "S2"}, lead))
    other = worker_appears(service, fake, lead, "S2", run_id)
    service.tick()
    answers: list = []

    def tell_s2():
        thread, out = in_thread(lambda: service.handle("tell", {"step": "S2", "text": "carry on"}, lead))
        thread.join(2)
        assert not thread.is_alive(), "S1's spawn holds S1's lock only"
        answers.extend(out)

    during(fake, "/create", tell_s2)
    ok(service.handle("spawn", {"step": "S1"}, lead))
    assert answers[0][1]["outcome"] == "delivered" and told_to(fake, other)[-1].endswith("carry on")


def test_a_key_revoked_while_its_tell_waits_on_the_spawn_is_refused(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    key = service.key_in(lead)
    held: list = []

    def revoke_while_waiting():
        thread, out = in_thread(lambda: service.handle("tell", {"step": "S1", "text": "note"}, lead, key=key))
        thread.join(0.3)
        service.keys.revoke(service.runs.run(run_id)["lead_identity"], "rotated")
        held.append((thread, out))

    during(fake, "/create", revoke_while_waiting)
    ok(service.handle("spawn", {"step": "S1"}, lead))
    thread, out = held[0]
    thread.join(5)
    status, body = out[0]
    assert status == 403 and "outcome" not in body, "checked again under the lock: no tell, no receipt"
    assert [i["kind"] for i in service.typist.pending()] == ["brief"]


def test_a_tell_that_outwaits_its_steps_spawn_is_refused_before_the_cli_gives_up(tmp_path, monkeypatch):
    from tldrack.lead import service as service_module

    monkeypatch.setattr(service_module, "TELL_WAIT_SECONDS", 0.2)
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    answers: list = []
    during(fake, "/create", lambda: answers.append(service.handle("tell", {"step": "S1", "text": "note"}, lead)))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    status, body = answers[0]
    assert status == 503 and body["outcome"] == "refused" and "nothing was queued" in body["reason"]
    assert receipt_of(service, lead, body["id"])["outcome"] == "refused"
    assert [i["kind"] for i in service.typist.pending()] == ["brief"], "never queued after the refusal"


@pytest.mark.parametrize("path", ["/create", "/group-join"])
def test_a_spawn_failed_by_the_worktree_plugin_refuses_the_tell_that_waited_on_it(tmp_path, path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    held: list = []
    answer = fake.worktree.handle_post

    def failing(p, query, body):
        if p == path:
            held.append(in_thread(lambda: service.handle("tell", {"step": "S1", "text": "note", "keep": True}, lead)))
            held[0][0].join(0.3)
            assert held[0][0].is_alive(), "the tell waits for this spawn"
            return 500, {"error": f"{path} failed"}
        return answer(p, query, body)

    fake.worktree.handle_post = failing
    status, _ = service.handle("spawn", {"step": "S1"}, lead)
    assert status == 502 and service.runs.step(run_id, "S1")["state"] == "failed"
    thread, out = held[0]
    thread.join(5)
    status, body = out[0]
    assert status == 409 and body["outcome"] == "refused" and "no live worker" in body["reason"]
    assert service.typist.pending() == [] and fake.typed == []


def test_a_follow_up_whose_create_fails_still_refuses_the_last_workers_kept_tell(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    session = worker_appears(service, fake, lead, "S1", run_id)
    fake.row(
        session, service.runs.step(run_id, "S1")["worker_lineage"], parent=service.runs.run(run_id)["lead_identity"], state="busy"
    )
    kept = ok(service.handle("tell", {"step": "S1", "text": "note", "keep": True}, lead))
    fake.drop(session)
    answer = fake.worktree.handle_post
    fake.worktree.handle_post = lambda p, q, b: (500, {"error": "no"}) if p == "/create" else answer(p, q, b)
    assert service.handle("spawn", {"step": "S1", "follow_up": True}, lead)[0] == 502
    assert receipt_of(service, lead, kept["id"])["dropped"] == "its worker was replaced by a new spawn"
    assert service.typist.pending() == []


def test_respawn_drop_and_supersede_end_kept_tells_with_their_receipts(tmp_path):
    from test_lead_unstarted import unstarted

    service, fake, _clock, lead, run_id, sessions = unstarted(tmp_path, steps=("S1",))
    session = sessions["S1"]
    fake.panes[session] = CLAUDE_BOX.replace("\n❯", "\n❯ a draft the operator is typing", 1)  # every tell waits
    first, second = (ok(service.handle("tell", {"step": "S1", "text": t, "keep": True}, lead)) for t in ("one", "two"))
    dropped = ok(service.handle("drop", {"queued": first["id"]}, lead))
    assert dropped["dropped"] == first["id"] and receipt_of(service, lead, first["id"])["dropped"] == "dropped by the lead"
    third = ok(service.handle("tell", {"step": "S1", "text": "three", "keep": True, "supersede": True}, lead))
    assert third["superseded"] == 1 and receipt_of(service, lead, second["id"])["dropped"] == "superseded"
    ok(service.handle("spawn", {"step": "S1", "respawn": True}, lead))
    assert receipt_of(service, lead, third["id"])["dropped"] == "its worker was killed by respawn, never started"
    fresh = ok(service.handle("tell", {"step": "S1", "text": "for the new one", "keep": True}, lead))
    [brief, note] = service.typist.pending(session)
    assert (brief["kind"], note["id"], note["after"], note["lineage"]) == ("brief", int(fresh["id"][2:]), brief["id"], None)


def test_kept_tells_per_worker_are_capped_with_a_receipt_and_supersede_makes_room(tmp_path):
    from tldrack.lead.tells import KEPT_MAX

    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    for n in range(KEPT_MAX):
        ok(service.handle("tell", {"step": "S1", "text": f"note {n}", "keep": True}, lead))
    status, body = service.handle("tell", {"step": "S1", "text": "one more", "keep": True}, lead)
    assert status == 429 and body["outcome"] == "refused" and f"at most {KEPT_MAX}" in body["reason"]
    assert receipt_of(service, lead, body["id"])["outcome"] == "refused"
    ok(service.handle("tell", {"step": "S1", "text": "an ordinary one is not capped"}, lead))
    replaced = ok(service.handle("tell", {"step": "S1", "text": "all of it", "keep": True, "supersede": True}, lead))
    assert replaced["superseded"] == KEPT_MAX + 1


def test_a_long_runs_history_never_hides_a_steps_spawn(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    for n in range(500):  # a long night of events after the spawn
        service.runs.event(run_id, "note", None, {"n": n})
    body = ok(service.handle("tell", {"step": "S1", "text": "note", "keep": True}, lead))
    assert body["outcome"] == "queued", "the brief it follows is found off the step's own spawn time"
    clock.now += SPAWN_GRACE_SECONDS + 1
    service.tick()
    assert service.runs.step(run_id, "S1")["state"] == "failed", "the spawn's grace still ends it"
    assert receipt_of(service, lead, body["id"])["dropped"].startswith("its worker's spawn failed")


def test_the_rung_back_fills_each_steps_spawn_time_from_its_newest_spawn_on_a_database_at_mains_version(tmp_path):
    import json
    import sqlite3

    from tldrack import rack_db

    path = tmp_path / "rack.sqlite"
    conn = sqlite3.connect(path, isolation_level=None)
    before = len(rack_db.MIGRATIONS) - 1  # this branch's rung is the last
    for script in rack_db.MIGRATIONS[:before]:
        conn.executescript(script)
    conn.execute(f"PRAGMA user_version = {before}")
    conn.execute(
        "INSERT INTO lead_runs (id, title, lead_identity, parallel_max, spawn_cap, state, created_at) "
        "VALUES ('R1', 'T', 'lead-id', 3, 10, 'open', 0)"
    )
    for n, sid in enumerate(("NEVER", "ONCE", "AGAIN")):
        conn.execute(
            "INSERT INTO lead_steps (run_id, step_id, ord, title, brief, kind, lane, after, state) "
            "VALUES ('R1', ?, ?, ?, 'do it', 'change', 'claude', '[]', ?)",
            (sid, n, sid, "pending" if sid == "NEVER" else "working"),
        )
    events = [("ONCE", "spawned", 100.0), ("AGAIN", "spawned", 200.0), ("AGAIN", "failed", 250.0), ("AGAIN", "spawned", 300.0)]
    events += [("ONCE", "ready", 400.0), (None, "spawned", 500.0)]  # a later event of another kind, and one of no step
    for sid, kind, at in events:
        conn.execute(
            "INSERT INTO lead_events (run_id, at, kind, step_id, detail, wakes) VALUES ('R1', ?, ?, ?, ?, 0)",
            (at, kind, sid, json.dumps({})),
        )
    conn.close()
    with rack_db.RackDb(path).read() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == rack_db.SCHEMA_VERSION
        got = {r["step_id"]: r["spawned_at"] for r in conn.execute("SELECT step_id, spawned_at FROM lead_steps")}
    assert got == {"NEVER": None, "ONCE": 100.0, "AGAIN": 300.0}, "never spawned, spawned once, and the newest respawn"


def test_step_locks_are_the_runs_real_steps_only_and_go_with_the_run(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    for made_up in ("S9", "x" * 40, ""):
        status, body = service.handle("tell", {"step": made_up, "text": "note"}, lead)
        assert status == 404 and body["outcome"] == "refused", "refused with its receipt, as before"
        assert service.handle("spawn", {"step": made_up}, lead)[0] == 404
    assert service._spawns == {}, "a made-up name never grows the table"
    ok(service.handle("spawn", {"step": "S1"}, lead))
    assert set(service._spawns) == {(run_id, "S1")}
    ok(service.handle("abandon", {"step": "S1", "reason": "plan changed"}, lead))
    ok(service.handle("end", {"report": "done"}, lead))
    assert service._spawns == {}
