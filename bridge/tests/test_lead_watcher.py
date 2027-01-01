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

from lead_fakes import CLAUDE_BOX, H1, Clock, build, worker_appears, launch_and_start, ok, publish
from test_lead_long_tell import NOTE, worker_reads
from test_lead_plan import NOW, TODAY, base, note, on_disk

from tldrack import plan_cli, plan_doc, plan_page
from tldrack.lead import plan_link
from tldrack.lead.service import WAIT_GRACE_SECONDS
from tldrack.lead.tells import DELIVERED, QUEUED
from tldrack.plans import PlanStore

from tldrack.lead import stall
from tldrack.lead.service import Bridge
from tldrack.notify import NotifyConfig, NotifyDaemon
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


def test_green_while_busy_wakes_once_more_when_the_published_worker_settles():
    green = facts("busy", stage="ready", pr_url="https://github.com/o/r/pull/1", pr_state="open", ci="passing")
    published = step("published", observed={**green, "ci": "pending"})
    free = {**green, "worker_state": "free"}
    timeline = [(100, green), (110, free), (120, free), (130, free), (140, green), (150, free), (170, free)]
    _, events = walk(timeline, published)
    assert events == [("ci", {"ci": "passing"}), ("ci", {"ci": "passing", "worker_free": True})]
    red = {**free, "ci": "failing"}
    _, events = walk([(100, green), (110, red), (120, red)], published)
    assert events == [("ci", {"ci": "passing"}), ("ci", {"ci": "failing"})]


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
    assert tui.keys == [keys] and tui.enters == 1 and fake.pushes == fake.pages == []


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


def test_a_draft_holds_the_wake_and_is_paged_once_then_the_wake_lands(tmp_path):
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
    assert tui.keys == [] and len(fake.pages) == 1, "said once, never once a tick"
    title, body = fake.pages[0]
    assert title == "COORDINATOR STALLED" and lead in body and "a draft is in the input box" in body
    assert "404 or 410" not in body, "a pointer, never the payload"
    assert sum("COORDINATOR STALLED" in entry for entry in logs) == 1
    tui.draft = ""
    service.tick()
    assert len(tui.keys) == 1 and service.runs.unwoken(run_id) == []
    assert service.row_fields({"session": lead})["lead"]["stalled"] is None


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
    assert tui.keys == [] and tui.enters == 0 and fake.pushes == fake.pages == [], "the notifier owns a lead waiting on a prompt"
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


def test_background_flaps_after_a_settle_wake_once_per_confirmed_turn(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    session = worker_appears(service, fake, lead, "S1", run_id)
    row = next(r for r in fake.rows if r["session"] == session)
    ended = clock.now
    service.bridge.worker_turn_end = lambda name: ended if name == session else None

    def settle(svc):
        for state in ("background", "free", "free"):
            clock.now += IDLE_SETTLE_SECONDS + 1
            row["state"] = state
            svc.tick()
        return sum(e["kind"] == "stopped" for e in svc.runs.history(run_id, 500))

    assert settle(service) == 1
    rebuilt, _, _ = build(tmp_path, clock)
    rebuilt.bridge = service.bridge
    assert settle(rebuilt) == 1
    ended = clock.now  # a new turn ended between ticks
    assert settle(rebuilt) == 2


def test_the_last_tool_was_refused_while_a_work_child_still_runs(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    session = worker_appears(service, fake, lead, "S1", run_id)
    row = next(r for r in fake.rows if r["session"] == session)
    cursor = service.runs.history(run_id, 1)[0]["id"]
    wait = {"waiter": "after-policy", "slice": 0, "after": cursor}
    assert ok(service.handle("wait", {**wait, "first": True}, lead))["event"] is None

    row["state"] = "background"
    ended = clock.now
    service.bridge.worker_turn_end = lambda name: ended if name == session else None
    service.tick()
    assert service.runs.next_wake(run_id, cursor) is None
    # The transcript caught up after Stop. The worker is still waiting on a shell.
    service.bridge.last_tool_denied = lambda name, at: name == session and at == ended
    clock.now += 5
    service.tick()
    wake = ok(service.handle("wait", wait, lead))
    assert wake["event"]["kind"] == "blocked" and wake["event"]["detail"] == {"permission_denied": True}
    assert "refused by policy" in wake["text"] and "background" in wake["text"]
    assert service.runs.step(run_id, "S1")["state"] == "working"
    for state in ("background", "free", "free"):
        row["state"] = state
        clock.now += IDLE_SETTLE_SECONDS + 1
        service.tick()
    assert service.runs.next_wake(run_id, wake["cursor"]) is None


def test_a_policy_refusal_needs_its_own_unreported_turn():
    denied = {**facts("background"), "turn_end": 99, "last_tool_denied": True}
    assert not walk_asked([(100, denied)])[1]
    for change in ({"turn_end": None}, {"worker_lineage": "other"}, {"reported_at": 100}, {"told": {"id": 1, "at": 100}}):
        assert not run_observe(step(), {**denied, **change})[1]
    assert not run_observe(step("ready"), denied)[1]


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
    with service.typist.db.read() as conn:  # the stall watch reads a wake's row: never bound, never kept (lead/stall.py)
        wakes = [dict(r) for r in conn.execute("SELECT after, keep, delivered_at FROM typed_queue WHERE kind = 'wake'")]
    assert wakes and all(w["after"] is None and w["keep"] == 0 and w["delivered_at"] for w in wakes)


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


def test_a_held_runs_kept_tell_stays_queued_while_the_hold_refuses_its_respawn_and_is_still_delivered(tmp_path):
    """lead/runs.py § A HELD RUN: a hold refuses the spawn before any kill or claim, so the tells waiting for the
    worker it would have replaced are neither REPLACED nor SPAWN_FAILED; and a tell is still a verb a hold allows."""
    from test_lead_unstarted import unstarted

    service, fake, _clock, lead, run_id, sessions = unstarted(tmp_path, steps=("S1",))
    session = sessions["S1"]
    fake.panes[session] = CLAUDE_BOX.replace("\n❯", "\n❯ a draft the operator is typing", 1)  # every tell waits
    ok(service.handle("hold", {"reason": "operator: review first"}, lead))
    kept = ok(service.handle("tell", {"step": "S1", "text": "review note", "keep": True}, lead))
    assert kept["outcome"] == "queued", "a held run's lead still tells its workers"
    status, body = service.handle("spawn", {"step": "S1", "respawn": True}, lead)
    assert status == 409 and "held since" in body["error"], body
    service.runs.lift_hold(run_id, by=lead, operator_said="go on")
    looked = service.bridge.capture

    def held_meanwhile(name):  # the hold lands after the respawn's first read, before its kill
        if service.runs.run(run_id)["hold"] is None:
            service.runs.hold(run_id, by=lead, reason="operator: stop again")
        return looked(name)

    service.bridge.capture = held_meanwhile
    status, body = service.handle("spawn", {"step": "S1", "respawn": True}, lead)
    assert status == 409 and "its worker lives" in body["error"], body
    service.bridge.capture = looked
    for _ in range(3):
        service.tick()
    assert fake.killed == [] and service.runs.step(run_id, "S1")["state"] != "failed"
    waiting = receipt_of(service, lead, kept["id"])
    assert waiting["now"] == "queued" and waiting["keep"] is True and undelivered(service, run_id) == []
    fake.panes[session] = CLAUDE_BOX  # the draft goes: the tell lands, the run still held
    for _ in range(3):
        service.tick()
    assert receipt_of(service, lead, kept["id"])["now"] == "delivered" and service.runs.run(run_id)["hold"]
    assert any(text.endswith("review note") for text in told_to(fake, session))


def test_a_tell_bound_to_a_spawn_the_hold_overtook_reaches_its_worker_after_its_brief(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    session = service.runs.step(run_id, "S1")["worker_session"]
    ok(service.handle("hold", {"reason": "operator: review first"}, lead))
    kept = ok(service.handle("tell", {"step": "S1", "text": "review note", "keep": True}, lead))
    [brief_line, note] = service.typist.pending(session)
    assert note["after"] == brief_line["id"] and note["lineage"] is None, "bound behind the spawn's brief, held or not"
    clock.now += SPAWN_GRACE_SECONDS / 2
    service.tick()
    assert receipt_of(service, lead, kept["id"])["now"] == "queued" and undelivered(service, run_id) == []
    worker_appears(service, fake, lead, "S1", run_id)
    for _ in range(3):
        service.tick()
    first, second, *more = told_to(fake, session)
    assert "tldrack lead brief" in first and second.endswith("review note") and more == []
    assert service.runs.run(run_id)["hold"], "the worker in flight ran; the run is still held"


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
    # The rung that adds `spawned_at`, found by what it does: a later rung moves it off the end.
    (before,) = [n for n, rung in enumerate(rack_db.MIGRATIONS) if "ADD COLUMN spawned_at " in rung]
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


# ── an overdue wake: shown, COORDINATOR STALLED, paged once (lead/stall.py; LEAD plan "Keep a LEAD run moving overnight",
# step 1.5). A fake clock crosses the threshold and a fake operator sink answers each page (lead_fakes.py `page`).


def wait(service, clock, seconds, step=60.0):
    """Let `seconds` pass with the watcher ticking every `step`, landing just before the caller's own tick: the
    bridge awake and watching all along (sleep is `Clock.sleep`)."""
    end = clock.now + seconds
    while clock.now + step < end:
        clock.now += step
        service.tick()
    clock.now = end


def _stalled_line(text):
    return next(line for line in text.splitlines() if line.startswith("wake: "))


def test_the_threshold_is_five_minutes_unless_the_operator_says_otherwise():
    assert stall.stall_seconds({}) == (300.0, None)
    assert stall.stall_seconds({stall.STALL_ENV: "0.5"}) == (30.0, None)
    for bad in ("soon", "0", "-3", "99999"):
        seconds, warning = stall.stall_seconds({stall.STALL_ENV: bad})
        assert seconds == 300.0 and stall.STALL_ENV in warning


def test_why_a_wake_has_not_landed():
    free, busy = {"state": "free"}, {"state": "busy"}
    turns = ("busy", "background", "attention")
    assert stall.why_unheard({"hold": "a draft is in the input box"}, None, turns) == stall.NO_LEAD
    assert stall.why_unheard({"hold": None, "last_hold": "the agent is busy"}, free, turns) == "the agent is busy"
    assert stall.why_unheard({"hold": None, "last_hold": None, "typed_at": 5.0}, free, turns) == stall.AWAITING_RECEIPT
    assert stall.why_unheard({"hold": None, "last_hold": None}, busy, turns) == stall.MID_TURN
    assert stall.why_unheard(None, free, turns) == stall.NOT_QUEUED
    assert stall.why_unheard({"hold": None, "last_hold": None}, free, turns) == stall.NOT_TRIED


def test_a_turn_restarts_the_clock_and_only_confirmed_handling_closes_an_episode():
    wake = {"event": 1, "since": 0.0, "events": 2, "reason": "r"}

    def tick(record, now, *, in_turn=False, unheard=(1, 2), current=wake):
        return stall.advance(record, current, unheard=set(unheard), deliverable=not in_turn, now=now, threshold=300.0)

    record, edge = tick(None, 10.0)
    assert record == {"free_since": 10.0, "episode": None} and edge is None
    record, edge = tick(record, 200.0, in_turn=True)
    assert record is None and edge is None, "mid-turn: the lead hears its wake when the turn ends"
    record, _ = tick(record, 400.0)
    record, edge = tick(record, 699.0)
    assert edge is None, "the clock counts from the turn's end, not from the event"
    record, edge = tick(record, 700.0)
    assert edge == "opened" and record["episode"]["since"] == 400.0 and record["episode"]["event"] == 1
    record, edge = tick(record, 800.0, in_turn=True)
    assert edge is None and record["episode"], "turning busy is not hearing: the episode stays open"
    assert tick(record, 900.0, unheard=(), current=None) == (None, "closed")


def test_an_episode_belongs_to_its_own_wake():
    first = {"event": 1, "since": 0.0, "events": 2, "reason": "r"}
    later = {"event": 2, "since": 100.0, "events": 1, "reason": "r"}
    record, edge = stall.advance(None, first, unheard={1, 2}, deliverable=True, now=0.0, threshold=300.0)
    record, edge = stall.advance(record, first, unheard={1, 2}, deliverable=True, now=300.0, threshold=300.0)
    assert edge == "opened"
    # Its own event is heard; a later one still waits: the stall is over, and the later wake's clock starts now.
    record, edge = stall.advance(record, later, unheard={2}, deliverable=True, now=500.0, threshold=300.0)
    assert edge == "closed" and record == {"free_since": 500.0, "episode": None}
    record, edge = stall.advance(record, later, unheard={2}, deliverable=True, now=799.0, threshold=300.0)
    assert edge is None, "not a stall carried over: a later stall waits a whole threshold of its own"
    record, edge = stall.advance(record, later, unheard={2}, deliverable=True, now=800.0, threshold=300.0)
    assert edge == "opened" and record["episode"]["event"] == 2 and record["episode"]["since"] == 500.0


def test_a_failed_page_backs_off_and_an_off_channel_is_looked_at_again():
    page = {"state": "due", "attempts": 0, "next_try": 0.0, "sent_at": None, "error": None}
    tries = []
    now = 0.0
    for _ in range(7):
        page = stall.paged(page, False, "transport", now)
        tries.append(page["next_try"] - now)
        now = page["next_try"]
    assert tries == [30.0, 60.0, 120.0, 240.0, 480.0, 900.0, 900.0] and page["attempts"] == 7
    off = stall.paged(page, False, "unconfigured", now)
    assert off["state"] == "off" and off["attempts"] == 7 and off["next_try"] == now + stall.OFF_RECHECK_SECONDS
    sent = stall.paged(off, True, "sent", now)
    assert sent["state"] == "sent" and sent["sent_at"] == now and not stall.page_due({"page": sent}, now + 10**6)
    for _ in range(2000):  # no cap: an outage as long as the night is retried every 15 min, and never overflows
        page = stall.paged(page, False, "transport", now)
    assert page["state"] == "retrying" and page["next_try"] == now + stall.RETRY_MAX_SECONDS and page["attempts"] == 2007


def test_a_spent_budget_and_an_unusable_topic_are_looked_at_again_and_never_counted():
    page = {"state": "retrying", "attempts": 3, "next_try": 0.0, "sent_at": None, "error": "transport"}
    held = stall.paged(page, False, "budget", 10.0)
    assert held["state"] == "held" and held["attempts"] == 3 and held["next_try"] == 10.0 + stall.OFF_RECHECK_SECONDS
    off = stall.paged(page, False, "no-sink", 10.0)
    assert off["state"] == "off" and off["attempts"] == 3 and stall.page_due({"page": off}, 10.0 + stall.OFF_RECHECK_SECONDS)


def test_a_permanent_refusal_fails_the_page_at_once():
    page = {"state": "due", "attempts": 0, "next_try": 0.0, "sent_at": None, "error": None}
    for reason in stall.PERMANENT_REASONS:
        failed = stall.paged(page, False, reason, 5.0)
        assert failed["state"] == "failed" and failed["error"] == reason and failed["next_try"] is None
        assert not stall.page_due({"page": failed}, 10**9)


def test_lead_status_shows_the_oldest_unheard_event_before_any_try(tmp_path):
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, [])
    clock.now += 125
    body = ok(service.handle("status", {}, lead))
    line = _stalled_line(body["text"])
    assert "1 event you had not heard, the oldest 2m (S1 asked)" in line and stall.NOT_QUEUED in line, line
    assert "COORDINATOR STALLED" not in line
    assert body["wake"]["reason"] == stall.NOT_QUEUED and body["wake"]["tried"] is False
    again = ok(service.handle("status", {}, lead))["text"].splitlines()
    assert not any(ln.startswith("wake: ") for ln in again), "shown once: the status read is hearing"


def test_one_overdue_wake_is_one_stalled_row_and_one_page_until_it_is_heard(tmp_path):
    logs = []
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, logs)
    tui.draft = "half a sentence of the operator's"
    service.tick()
    started = clock.now
    wait(service, clock, 299)
    service.tick()
    assert service.row_fields({"session": lead})["lead"]["stalled"] is None and fake.pages == []
    clock.now += 1
    service.tick()
    stalled = service.row_fields({"session": lead})["lead"]["stalled"]
    assert stalled == {
        "since": started,
        "opened_at": clock.now,
        "events": 3,
        "reason": "a draft is in the input box",
        "paged": "sent",
        "page_error": None,
    }
    ((title, body),) = fake.pages
    assert title == "COORDINATOR STALLED" and body == f"{lead} ({run_id}): 3 events unheard 5m: a draft is in the input box"
    (run,) = service.state_view()["runs"]
    assert run["stalled"] == stalled and run["wake"]["events"] == 3 and run["wake"]["tried"] is True
    for _ in range(30):
        clock.now += 60
        service.tick()
    assert len(fake.pages) == 1, "one page per episode, however long it lasts"

    # The bridge restarts mid-episode: the episode is on disk, so the rebuilt bridge draws it and pages nobody.
    rebuilt, _, _ = build(tmp_path, clock)
    rebuilt.bridge = service.bridge
    real_typist(rebuilt, clock, tui, logs)
    for _ in range(5):
        clock.now += 60
        rebuilt.tick()
    assert len(fake.pages) == 1 and rebuilt.row_fields({"session": lead})["lead"]["stalled"]["paged"] == "sent"

    # Recovery: the draft goes, the wake lands with a receipt, the row clears.
    tui.draft = ""
    rebuilt.tick()
    assert rebuilt.runs.unwoken(run_id) == [] and rebuilt.row_fields({"session": lead})["lead"]["stalled"] is None
    assert any("heard the stalled wake: the stall is over" in entry for entry in logs)
    assert rebuilt.state_view()["runs"][0]["stalled"] is None

    # A fresh incident is a fresh episode and a fresh page.
    tui.draft = "another draft"
    ok(rebuilt.handle("ask", {"text": "and the redirect?", "blocking": True}, rebuilt.runs.step(run_id, "S2")["worker_session"]))
    rebuilt.tick()
    wait(rebuilt, clock, 301)
    rebuilt.tick()
    assert len(fake.pages) == 2 and "1 event unheard 5m" in fake.pages[1][1]
    assert rebuilt.row_fields({"session": lead})["lead"]["stalled"]["events"] == 1


def test_lead_status_names_the_stall_and_the_page_and_reading_it_ends_the_episode(tmp_path):
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, [])
    tui.draft = "a draft"
    service.tick()
    wait(service, clock, 7 * 60)
    service.tick()
    line = _stalled_line(ok(service.handle("status", {}, lead))["text"])
    assert "3 events you had not heard, the oldest 7m" in line and "a draft is in the input box" in line
    assert "COORDINATOR STALLED on the operator's rack: the operator was paged." in line
    service.tick()
    assert service.row_fields({"session": lead})["lead"]["stalled"] is None, "the status read is confirmed handling"


def test_a_transient_page_failure_is_recorded_and_retried_with_backoff_once_sent(tmp_path):
    logs = []
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, logs)
    tui.draft = "a draft"
    fake.page_answers = [(False, "transport"), (False, "transport")]
    service.tick()
    wait(service, clock, 300)
    service.tick()
    stalled = service.row_fields({"session": lead})["lead"]["stalled"]
    assert len(fake.pages) == 1 and stalled["paged"] == "retrying" and stalled["page_error"] == "transport"
    clock.now += 29
    service.tick()
    assert len(fake.pages) == 1, "the first retry waits 30 s"
    clock.now += 1
    service.tick()
    assert len(fake.pages) == 2
    clock.now += 59
    service.tick()
    assert len(fake.pages) == 2, "the second waits 60 s"
    clock.now += 1
    service.tick()
    assert len(fake.pages) == 3 and service.row_fields({"session": lead})["lead"]["stalled"]["paged"] == "sent"
    for _ in range(20):
        clock.now += 60
        service.tick()
    assert len(fake.pages) == 3
    assert sum("page not sent (transport)" in entry for entry in logs) == 1, "said when it changes, not per retry"


def test_the_stall_page_says_the_push_name_and_never_the_label_the_rack_shows(tmp_path):
    """A label can be the prompt's own words (session_names.py `named_labels`), and a page leaves this machine."""
    for push_name, says in ((lambda session: None, None), (lambda session: "atlas-lead", "atlas-lead")):
        root = tmp_path / (says or "unnamed")
        root.mkdir()
        service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(root, [])
        service.bridge.worker_label = lambda session: "draft the merger memo"
        service.bridge.push_name = push_name
        tui.draft = "a draft"
        service.tick()
        wait(service, clock, 300)
        service.tick()
        ((title, body),) = fake.pages
        assert body.startswith(f"{says or lead} ({run_id})") and "merger" not in title + body


def test_a_sink_that_raises_is_a_failure_the_episode_retries(tmp_path):
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, [])
    tui.draft = "a draft"

    def broken(title, body):
        raise OSError("socket closed")

    service.bridge.page = broken
    service.tick()
    wait(service, clock, 300)
    service.tick()
    stalled = service.row_fields({"session": lead})["lead"]["stalled"]
    assert stalled["paged"] == "retrying" and stalled["page_error"] == "sink-failed: OSError"


def test_with_no_channel_configured_the_row_still_stalls_and_a_channel_set_up_later_pages(tmp_path):
    logs = []
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, logs)
    tui.draft = "a draft"
    service.bridge.page = Bridge.page  # the dataclass default: a bridge with no phone pushes
    service.tick()
    wait(service, clock, 300)
    service.tick()
    stalled = service.row_fields({"session": lead})["lead"]["stalled"]
    assert stalled["paged"] == "off" and stalled["page_error"] == "unconfigured"
    for _ in range(9):
        clock.now += 60
        service.tick()
    assert sum("page not sent (unconfigured)" in entry for entry in logs) == 1, "said once, not every recheck"
    service.bridge.page = fake.page  # the operator sets up ntfy
    clock.now += 60
    service.tick()
    assert len(fake.pages) == 1 and service.row_fields({"session": lead})["lead"]["stalled"]["paged"] == "sent"


def test_a_lead_mid_turn_never_stalls_and_a_run_with_no_lead_does(tmp_path):
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, [])
    row = next(r for r in fake.rows if r["session"] == lead)
    row["state"] = "busy"
    for _ in range(30):
        clock.now += 60
        service.tick()
    assert fake.pages == [] and service.row_fields({"session": lead})["lead"]["stalled"] is None
    fake.drop(lead)  # the lead dies overnight: nobody resuming it is the stall
    service.tick()
    wait(service, clock, 300)
    service.tick()
    (run,) = service.state_view()["runs"]
    assert run["stalled"]["reason"] == stall.NO_LEAD and run["wake"]["reason"] == stall.NO_LEAD
    ((title, body),) = fake.pages
    assert body.startswith(f"{lead} ({run_id}): 3 events unheard")


def test_an_ended_run_forgets_its_episode(tmp_path):
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, [])
    tui.draft = "a draft"
    service.tick()
    wait(service, clock, 300)
    service.tick()
    assert service.stalls.get(run_id)["episode"]
    with service.runs.db.write() as conn:  # ended by the operator's hand; how a lead ends one is test_lead_runs.py's
        conn.execute("UPDATE lead_runs SET state = 'ended' WHERE id = ?", (run_id,))
    service.tick()
    assert service.stalls.get(run_id) is None and service._stalled_view(run_id) is None
    assert json.loads((tmp_path / "runs" / "stalls.json").read_text())["runs"] == {}


def test_a_stall_book_that_cannot_be_read_starts_empty(tmp_path):
    path = tmp_path / "stalls.json"
    path.write_text("{not json")
    logs = []
    book = stall.StallBook(path, log=logs.append)
    assert book.get("R1") is None and logs and "starting empty" in logs[0]
    book.put("R1", {"free_since": 1.0, "episode": None})
    assert stall.StallBook(path).get("R1") == {"free_since": 1.0, "episode": None}


def test_the_stall_closes_when_its_own_wake_lands_and_a_later_stall_pages_afresh(tmp_path):
    logs = []
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, logs)
    tui.deaf = True  # the first wake's keys go in; its Enter does not take yet
    service.tick()
    (first,) = wake_lines(service, run_id)
    fake.page_answers = [(False, "transport")]
    wait(service, clock, 300)
    service.tick()
    assert service.row_fields({"session": lead})["lead"]["stalled"]["paged"] == "retrying" and len(fake.pages) == 1
    worker = service.runs.step(run_id, "S2")["worker_session"]
    ok(service.handle("ask", {"text": "and the redirect?", "blocking": False, "assume": "301"}, worker))
    service.tick()  # the later event waits in a line of its own, behind the typed one
    assert len(wake_lines(service, run_id)) == 2
    tui.take_enter()  # the stalled wake lands, with its hook
    service.tick()
    assert service.typist.lines([first["id"]])[first["id"]]["receipt"] == "hook"
    assert len(service.runs.unwoken(run_id)) == 1, "the later wake is still queued"
    assert service.row_fields({"session": lead})["lead"]["stalled"] is None, "its own wake was heard: no stall"
    clock.now += 60
    service.tick()
    assert len(fake.pages) == 1, "a page owed to a stall that is over never goes out"
    wait(service, clock, 240)
    service.tick()
    stalled = service.row_fields({"session": lead})["lead"]["stalled"]
    assert stalled["events"] == 1 and stalled["paged"] == "sent", "the later wake stalled too: a fresh episode"
    assert len(fake.pages) == 2 and "1 event unheard" in fake.pages[1][1]


def test_a_refused_page_fails_for_good_and_is_said_once(tmp_path):
    logs = []
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, logs)
    tui.draft = "a draft"
    fake.page_answers = [(False, "rejected")]
    service.tick()
    wait(service, clock, 300)
    for _ in range(120):
        service.tick()
        clock.now += 60
    stalled = service.row_fields({"session": lead})["lead"]["stalled"]
    assert len(fake.pages) == 1 and stalled["paged"] == "failed" and stalled["page_error"] == "rejected"
    assert sum("failed for good (rejected)" in entry for entry in logs) == 1


class _Sink:
    """An ntfy that is down: `status` is what it answers. None is no answer: `sent` says whether the request left
    first (a read timeout: it may have delivered) or never did (off the network)."""

    name = "ntfy-ish"

    def __init__(self, status, sent=True):
        self.tries, self.up, self.status, self.sent, self.last_refusal = 0, False, status, sent, None
        self.last_sent = sent

    def publish(self, **kwargs):
        self.tries += 1
        self.last_refusal = None if self.up else self.status
        self.last_sent = True if self.up else self.sent
        return self.up


def _paged_through_a_notifier(service, sink):
    class Store:
        def get(self):
            return NotifyConfig(topic="tldrack-ops-abcdefghijklmnop")

    notifier = NotifyDaemon(config_store=Store(), read_sessions=list, read_presence_count=lambda: 0, sink_factory=lambda _c: sink)
    service.bridge.page = lambda title, body: notifier.send_event(title, body, priority=4)
    return notifier


def test_an_outage_that_answers_spends_no_budget_and_the_page_goes_out_when_the_network_is_back(tmp_path):
    """The shared daily budget against the stall's retries: ntfy answers 503 from 01:00 to 02:30, the stall opens
    at 01:10, and the page must still reach the operator at 02:30. An answered refusal reached no phone, so the
    budget is untouched by the failed tries."""
    logs = []
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, logs)
    tui.draft = "a draft"
    sink = _Sink(503)
    notifier = _paged_through_a_notifier(service, sink)
    service.tick()  # 01:05, the wake held
    wait(service, clock, 300)
    service.tick()  # 01:10: the stall opens, ntfy refuses
    for _ in range(80 // 5):  # 80 minutes, a tick every five: past every retry's time
        clock.now += 300
        service.tick()
    assert sink.tries > 8, "no give-up: the page is still being tried"
    assert notifier.state()["sent_today"] == 0, "an answered refusal costs the budget nothing"
    assert service.row_fields({"session": lead})["lead"]["stalled"]["paged"] == "retrying"
    assert sum("page not sent (transport)" in line for line in logs) == 1, "said once, not on every retry"
    sink.up = True  # 02:30, the network is back
    wait(service, clock, stall.RETRY_MAX_SECONDS)
    service.tick()
    assert service.row_fields({"session": lead})["lead"]["stalled"]["paged"] == "sent"
    assert notifier.state()["sent_today"] == 1


def test_a_night_off_the_network_spends_no_budget_and_pages_at_the_first_success(tmp_path):
    """The Mac is awake and off the network all night: every try fails before its request leaves, reached no
    phone and costs nothing, so every other push keeps its budget and the page goes out when the network does."""
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, [])
    tui.draft = "a draft"
    sink = _Sink(None, sent=False)
    notifier = _paged_through_a_notifier(service, sink)
    service.tick()
    wait(service, clock, 300)
    service.tick()  # the stall opens
    for _ in range(12 * 60 // 5):  # twelve hours, a tick every five minutes
        clock.now += 300
        service.tick()
    assert sink.tries > notifier.state()["daily_budget"], "tried past the budget's size"
    assert notifier.state()["sent_today"] == 0, "and spent none of it"
    assert service.row_fields({"session": lead})["lead"]["stalled"]["paged"] == "retrying"
    sink.up = True  # the network is back
    wait(service, clock, stall.RETRY_MAX_SECONDS)
    service.tick()
    assert service.row_fields({"session": lead})["lead"]["stalled"]["paged"] == "sent"
    assert notifier.state()["sent_today"] == 1


def test_a_page_that_times_out_all_night_stops_at_the_budget_and_pages_once_after_the_rollover(tmp_path, monkeypatch):
    """A slow ntfy that delivers after its read timeout: every try reads `transport` and may have reached the
    phone. The budget bounds them, the page is held, and the next day's first try pages once."""
    import tldrack.notify as notify

    logs = []
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, logs)
    tui.draft = "a draft"
    sink = _Sink(None, sent=True)
    notifier = _paged_through_a_notifier(service, sink)
    budget = notifier.state()["daily_budget"]
    service.tick()
    wait(service, clock, 300)
    service.tick()  # the stall opens
    for _ in range(12 * 60 // 5):  # twelve hours, a tick every five minutes
        clock.now += 300
        service.tick()
    assert sink.tries == budget, "tries stop at the budget"
    assert notifier.state()["sent_today"] == budget
    stalled = service.row_fields({"session": lead})["lead"]["stalled"]
    assert stalled["paged"] == "held" and stalled["page_error"] == "budget"
    assert sum("page not sent" in line for line in logs) == 2, "said when it went to retrying, then to held"
    today = notify.local_day()
    monkeypatch.setattr(notify, "local_day", lambda stamp=None: today + 1)  # the rollover
    sink.up = True
    wait(service, clock, stall.OFF_RECHECK_SECONDS)
    service.tick()
    assert service.row_fields({"session": lead})["lead"]["stalled"]["paged"] == "sent"
    assert sink.tries == budget + 1 and notifier.state()["sent_today"] == 1, "paged once"
    for _ in range(12):
        clock.now += 300
        service.tick()
    assert sink.tries == budget + 1, "and never again for this episode"


def test_a_stall_after_the_budget_is_spent_pages_once_it_rolls_over(tmp_path):
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, [])
    tui.draft = "a draft"
    fake.page_answers = [(False, "budget")] * 3  # 23:00 on a busy day
    service.tick()
    wait(service, clock, 300)
    service.tick()
    stalled = service.row_fields({"session": lead})["lead"]["stalled"]
    assert stalled["paged"] == "held" and stalled["page_error"] == "budget"
    for _ in range(3):
        wait(service, clock, stall.OFF_RECHECK_SECONDS)
        service.tick()
    assert len(fake.pages) == 4 and service.row_fields({"session": lead})["lead"]["stalled"]["paged"] == "sent"
    assert service.stalls.get(run_id)["episode"]["page"]["attempts"] == 1, "only the send was a try"


def test_a_topic_fixed_while_the_episode_is_open_still_pages(tmp_path):
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, [])
    tui.draft = "a draft"
    fake.page_answers = [(False, "no-sink")]  # a topic the bridge cannot use
    service.tick()
    wait(service, clock, 300)
    service.tick()
    assert service.row_fields({"session": lead})["lead"]["stalled"]["paged"] == "off"
    wait(service, clock, stall.OFF_RECHECK_SECONDS)  # the operator fixes notify.json
    service.tick()
    assert len(fake.pages) == 2 and service.row_fields({"session": lead})["lead"]["stalled"]["paged"] == "sent"


def test_time_nobody_watched_restarts_the_clock_and_an_open_episode_stays():
    wake = {"event": 1, "since": 0.0, "events": 1, "reason": "r"}
    record, _ = stall.advance(None, wake, unheard={1}, deliverable=True, now=0.0, threshold=300.0)
    record, edge = stall.advance(record, wake, unheard={1}, deliverable=True, now=600.0, threshold=300.0, after_gap=True)
    assert edge is None and record["free_since"] == 600.0, "ten minutes asleep are not ten minutes of stall"
    record, edge = stall.advance(record, wake, unheard={1}, deliverable=True, now=900.0, threshold=300.0)
    assert edge == "opened"
    record, edge = stall.advance(record, wake, unheard={1}, deliverable=True, now=5000.0, threshold=300.0, after_gap=True)
    assert edge is None and record["episode"]["opened_at"] == 900.0, "an open episode is not a clock to restart"


def test_a_sleep_right_after_a_wake_was_typed_pages_nobody_when_it_lands_on_waking(tmp_path):
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, [])
    tui.deaf = True  # typed; the Enter is uncertain
    service.tick()
    assert len(service.runs.unwoken(run_id)) == 3
    clock.sleep(10 * 60)  # the machine sleeps: no tick for ten minutes
    service.tick()
    assert fake.pages == [] and service.row_fields({"session": lead})["lead"]["stalled"] is None
    tui.deaf = False
    tui.take_enter()  # seconds after waking the wake lands
    service.tick()
    assert service.runs.unwoken(run_id) == [] and fake.pages == []


def test_restarts_and_slow_ticks_are_not_sleep_and_the_stall_still_opens(tmp_path):
    logs = []
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, logs)
    tui.draft = "a draft"
    service.tick()
    started = clock.now
    for _ in range(2):  # a bridge restarted every two minutes: the persisted clock carries on
        clock.now += 120
        service, _, _ = build(tmp_path, clock)
        service.bridge = fake.bridge()
        real_typist(service, clock, tui, logs)
        service.tick()
    assert fake.pages == []
    clock.now += 150  # a tick slower than the gap, with the machine awake: both clocks moved alike
    service.tick()
    assert clock.now - started == 390 and len(fake.pages) == 1
    assert service.row_fields({"session": lead})["lead"]["stalled"]["since"] == started


def test_the_book_drops_a_record_it_cannot_read_with_one_line_and_keeps_the_rest(tmp_path):
    good = {"free_since": 5.0, "episode": None}
    sent = {"state": "sent", "attempts": 1, "next_try": None, "sent_at": 9.0, "error": None}
    episode = {"opened_at": 9.0, "since": 4.0, "event": 7, "page": sent}
    bad = {
        "R1": {"free_since": 5.0, "episode": {"event": 7, "page": sent}},  # no `since`, no `opened_at`
        "R2": {"free_since": 5.0, "episode": {**episode, "page": {"attempts": 1}}},
        "R3": {"free_since": "soon", "episode": None},
        "R4": ["not", "a", "record"],
        "R5": {"free_since": None, "episode": {**episode, "event": True}},
        "R6": {"free_since": None, "episode": {**episode, "page": {**sent, "next_try": float("inf")}}},
        "R7": {"free_since": float("nan"), "episode": None},
        "R8": {"free_since": None, "episode": {**episode, "page": {**sent, "attempts": -1_000_000}}},
        "R10": {"free_since": -5.0, "episode": None},
        "R11": {"free_since": None, "episode": {**episode, "since": float("-inf")}},
        "R12": {"free_since": None, "episode": {**episode, "event": -3}},
    }
    path = tmp_path / "stalls.json"
    # json.dumps writes NaN and Infinity, and json.loads reads them back: the shapes a hand-edited file can hold.
    path.write_text(json.dumps({"version": 1, "runs": {"R0": good, "R9": {"free_since": 1.0, "episode": episode}, **bad}}))
    logs = []
    book = stall.StallBook(path, log=logs.append)
    assert book.get("R0") == good and book.get("R9")["episode"] == episode
    assert all(book.get(k) is None for k in bad) and len(logs) == len(bad)
    assert all("dropped" in line for line in logs)


def test_a_stall_record_that_breaks_a_tick_is_dropped_and_the_other_runs_tick_on(tmp_path):
    logs = []
    service, fake, clock, lead, run_id, tui = _titled_lead_with_a_question_and_two_ready(tmp_path, logs)
    tui.draft = "a draft"
    service.tick()
    service.stalls.put(run_id, {"free_since": "soon", "episode": None})  # written past the load check: it raises
    service.tick()
    assert sum("stall record dropped" in line for line in logs) == 1
    wait(service, clock, 60 + 300)  # a clean record's clock starts at the next tick
    service.tick()
    assert len(fake.pages) == 1, "the run watches again from a clean record"


# ── the overnight run, end to end (LEAD plan "Keep a LEAD run moving overnight": its acceptance) ──────────────
# ONE scenario composes what the sections above (and test_lead_restart.py, test_lead_plan.py) test alone, in the
# order a night brings it, on their own fakes: the Clock, the ntfy stand-in `_Sink` behind the real notifier,
# FakeGh, and `TitledLead` for every pane, driven through the typist's own tmux path. The four outcomes:
#   the resumed lead wakes · the stalled row pages the operator · close waits for merge · the worker reads every
#   character.
# Everything here is SIMULATED time on fakes: no Claude turn, no tmux, no network. What a real run showed is the
# pull request's to report, never this file's.


class _Panes:
    """Every pane of the rack as the typist's own tmux path reaches it: a `TitledLead` per session."""

    def __init__(self) -> None:
        self.tuis: dict[str, TitledLead] = {}
        self.typist: PaneTypist | None = None

    def __getitem__(self, session: str) -> TitledLead:
        tui = self.tuis.setdefault(session, TitledLead(session))
        tui.note_prompt = self.typist.note_prompt  # the hook reaches the typist the bridge runs now
        return tui

    def run(self, argv: list[str]) -> bool:
        return self[argv[argv.index("-t") + 1].removeprefix("=").removesuffix(":")].run(argv)

    def capture(self, session: str) -> str | None:
        return self[session].capture(session)


class _Night:
    """What the night showed, sanitized (counts, verdicts, step ids), each at the minute of simulated time it was
    seen. Printed at the end: `pytest -s` shows it, and a failure shows it up to the failing step."""

    def __init__(self, clock) -> None:
        self.clock, self.start, self.seen = clock, clock.now, []

    def saw(self, outcome: str, fact: str) -> None:
        self.seen.append({"minute": round((self.clock.now - self.start) / 60, 1), "outcome": outcome, "fact": fact})

    def text(self) -> str:
        return json.dumps({"simulated time": self.seen}, ensure_ascii=False, indent=1)


def _overnight_bridge(tmp_path, clock, panes: _Panes, sink: _Sink, mirror, fake=None):
    """The bridge on the test's rack.sqlite, wired as main.py wires it: lines through the typist's tmux path, a
    page through a notifier, plans from the mirror. With `fake`, a restart: the same machine, nothing in memory."""
    service, _, _ = build(tmp_path, clock)
    if fake is not None:
        service.bridge, service.fake = fake.bridge(), fake
    service.bridge.plan_for_path = mirror.plan_for_path
    service.typist = panes.typist = PaneTypist(
        service.runs.db, capture=panes.capture, run=panes.run, clock=clock, sleep=lambda _s: None
    )
    service.notifier = _paged_through_a_notifier(service, sink)
    return service


def _as_lead(service, verb, payload, key):
    """A lead verb from Claude's background host: the lead's key, no pane, no session (lead/keys.py)."""
    return service.handle(verb, payload, None, key, None)


def _minutes(service, clock, minutes, *, each=None):
    for _ in range(minutes):
        clock.now += 60
        if each is not None:
            each()
        service.tick()


def _row(fake, session):
    return next(r for r in fake.rows if r["session"] == session)


def _next(view) -> set:
    return {(a["verb"], a.get("step")) for a in view["next"]}


QUESTION = "Drop the legacy table now, or keep it one more release?"  # only the operator can say
ANSWER = "keep it one release"


def test_the_overnight_run_wakes_pages_waits_for_merge_and_delivers_every_character(tmp_path, monkeypatch):
    clock, panes, sink = Clock(), _Panes(), _Sink(503)
    plan_path = tmp_path / "docs" / "plan.html"
    plan_path.parent.mkdir()
    plan_path.write_text(plan_page.new_page(base()), encoding="utf-8")
    mirror = PlanStore(tmp_path / "plans")
    monkeypatch.setattr(
        plan_cli, "bridge_call", lambda path, body=None, **_: mirror.put(body["path"], body["plan"], body["page"]) or {"ok": True}
    )
    monkeypatch.setattr(plan_cli, "own_session", lambda: None)
    service = _overnight_bridge(tmp_path, clock, panes, sink, mirror)
    fake = service.fake
    night = _Night(clock)

    # ── evening: the operator starts a LEAD on the whole plan, under AUTO-MERGE ──────────────────────────────
    lead = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    ok(service.handle("merge-mode", {"lead": lead, "merge": "auto"}, None))
    ok(service.handle("ceiling", {"lead": lead, "parallel": 4}, None))
    started = {"title": "T", "plan_text": "x", "plan_path": str(plan_path), "parallel": 4, "whole_plan": True}
    run_id = ok(service.handle("start", started, lead))["run"]
    note("Read the budget first", plan_path)  # a note for a step nobody has registered yet
    registered = plan_doc.brief_text(on_disk(plan_path), "2.2", str(plan_path), led=True)
    steps = [
        {"id": "S1", "title": "Move parsing", "brief": "b", "plan_step": "2.1"},
        {"id": "S2", "title": "A load timeline", "brief": "b"},
        {"id": "S3", "title": "Retire the legacy table", "brief": "b"},
        {"id": "S4", "title": "Pick the default", "brief": registered, "plan_step": "2.2"},
    ]
    ok(service.handle("step", {"steps": steps}, lead))
    workers = {}
    for sid in ("S1", "S2", "S3"):
        ok(service.handle("spawn", {"step": sid}, lead))
        workers[sid] = worker_appears(service, fake, lead, sid, run_id)
    service.tick()
    for worker in workers.values():
        assert service.typist.last_line(worker, "brief")["receipt"] == "hook", "each brief landed, proved by its hook"
        _row(fake, worker).update(state="busy", prompted=True)
    ok(service.handle("status", {}, lead))

    # ── the resumed lead wakes ───────────────────────────────────────────────────────────────────────────────
    # Claude moves the lead's conversation into its background host: a new conversation and no pane. The pane
    # stays on the rack showing the host: keys typed there land on screen, and no Enter reaches the lead.
    launch_key, parked = service.key_in(lead), fake.park(lead)
    panes[lead].deaf = True
    assert service.handle("status", {}, None, None, None)[1]["code"] == "no_key"
    key = ok(service.handle("bind", {"conversation": parked}, None, None, None))["key"]
    assert service.keys.identity_for(launch_key) is None and ok(_as_lead(service, "status", {}, key))["run"] == run_id
    night.saw("wakes", "the parked lead bound its key with no pane and reads its own run")
    assert ok(_as_lead(service, "wait", {"waiter": "harness-one", "slice": 0, "first": True}, key))["event"] is None
    s2 = service.runs.step(run_id, "S2")["branch"]
    publish(fake, s2, ci="pending")
    fake.worktree.worker(s2).update(pr_url="https://github.com/o/r/pull/8")
    _row(fake, workers["S2"])["state"] = "free"
    service.tick()
    handed = ok(_as_lead(service, "wait", {"waiter": "harness-one", "slice": 0}, key))
    assert (handed["event"]["kind"], handed["event"]["step_id"]) == ("ready", "S2"), handed
    ok(_as_lead(service, "wait", {"ack": handed["cursor"]}, key))
    ok(_as_lead(service, "status", {}, key))  # its harness re-invoked it: the lead acting is the receipt
    assert service.runs.unwoken(run_id) == [] and panes[lead].keys == [], "heard through the wait; nothing typed"
    night.saw("wakes", "S2 ready reached the parked lead through its background wait alone")

    # ── a missed pane wake: the harness never re-arms, the row stalls and pages ──────────────────────────────
    # Meanwhile S1's worker runs a long test in the background: its row reads background, with a transient free.
    s1_states = iter(["background"] * 4 + ["free"] + ["background"] * 200)
    s1_running = lambda: _row(fake, workers["S1"]).update(state=next(s1_states))  # noqa: E731
    asked = ok(service.handle("ask", {"text": QUESTION, "blocking": True}, workers["S3"]))["question"]
    _row(fake, workers["S3"])["state"] = "free"  # it ends its turn to wait
    service.tick()
    (missed,) = panes[lead].keys
    assert missed.startswith(f'<rack-wake run="{run_id}"') and "S3 asked" in missed and QUESTION not in missed
    (line,) = [w for w in wake_lines(service, run_id) if w["text"] == missed]
    assert line["typed_at"] and line["entered_at"] and line["delivered_at"] is None, "typed and entered, never heard"
    night.saw("pages", "the wake was typed into the pane and never heard: the injected miss")
    _minutes(service, clock, int(service.stall_seconds // 60) - 1, each=s1_running)
    assert service.row_fields({"session": lead})["lead"]["stalled"] is None, "under the threshold: quiet"
    _minutes(service, clock, 1, each=s1_running)
    episode = service.row_fields({"session": lead})["lead"]["stalled"]
    assert episode["paged"] == "retrying" and sink.tries == 1, "ntfy answered 503 at the moment the stall opened"
    night.saw("pages", "COORDINATOR STALLED on the lead's row; ntfy refused the first page (503)")
    sink.up = True
    _minutes(service, clock, 1, each=s1_running)
    assert service.row_fields({"session": lead})["lead"]["stalled"]["paged"] == "sent"
    assert sink.tries == 2 and service.notifier.state()["sent_today"] == 1
    night.saw("pages", "the retry after its backoff paged the operator once")
    # The operator's phone points at the lead; its harness comes back. The unproved pane line stops counting after
    # the grace, so the re-armed wait hands the question over, and the lead acting on it ends the episode.
    clock.now += WAIT_GRACE_SECONDS
    heard = ok(_as_lead(service, "wait", {"waiter": "harness-two", "slice": 0, "first": True}, key))
    assert (heard["event"]["kind"], heard["event"]["step_id"]) == ("asked", "S3"), heard
    ok(_as_lead(service, "wait", {"ack": heard["cursor"]}, key))
    ok(_as_lead(service, "status", {}, key))
    _minutes(service, clock, 30, each=s1_running)
    assert service.row_fields({"session": lead})["lead"]["stalled"] is None and service.runs.unwoken(run_id) == []
    assert panes[lead].keys == [missed] and sink.tries == 2, "never typed twice, never paged twice"
    night.saw("pages", "the re-armed wait handed the question over; the stall closed with one page sent")

    # ── the operator-only question goes to the inbox; independent work goes on ───────────────────────────────
    decision = ok(_as_lead(service, "escalate", {"question": asked, "blocking": True}, key))["key"]
    owner = service.inbox.source_of(decision)
    assert owner == {"source": "lead", "run_id": run_id, "state": "open", "steps": ["S3"]}
    assert service.inbox.parked_steps(run_id) == {"S3"}
    # S4 starts, and the lead's 3,000-character review note follows its brief, kept until delivered.
    ok(_as_lead(service, "spawn", {"step": "S4"}, key))
    told = ok(_as_lead(service, "tell", {"step": "S4", "text": NOTE, "from": "review", "keep": True}, key))
    assert told["outcome"] == QUEUED and told["ahead"] >= 1, "bound to the spawn, behind its brief"
    s4 = worker_appears(service, fake, lead, "S4", run_id)
    assert panes[s4].sent and "tldrack lead brief" in panes[s4].sent[0], "the brief first"
    _row(fake, s4).update(state="busy", prompted=True)
    service.tick()
    view = ok(_as_lead(service, "status", {}, key))
    assert not {v for v in _next(view) if v[1] == "S3"}, "S3 waits on the operator: nothing is asked of it"
    night.saw("inbox", "the question went to the inbox as this run's; S3 parked while S1, S2 and S4 worked")

    # ── the operator holds the run for the night ─────────────────────────────────────────────────────────────
    ok(_as_lead(service, "hold", {"reason": "operator: hold for the night"}, key))
    assert ok(_as_lead(service, "wait", {"waiter": "harness-three", "slice": 0, "first": True}, key))["held"]
    s1 = service.runs.step(run_id, "S1")["branch"]
    _minutes(service, clock, 30, each=s1_running)
    publish(fake, s1)  # S1's test finished green: ready with its PR
    fake.gh.open_pr(s1)
    _row(fake, workers["S1"])["state"] = "free"
    keeps_asking = lambda: ok(_as_lead(service, "wait", {"waiter": "harness-three", "slice": 0}, key))  # noqa: E731
    _minutes(service, clock, 60, each=keeps_asking)
    assert {e["kind"] for e in service.runs.unwoken(run_id)} >= {"ready", "ci"}, "S1's news waits, unwoken"
    view = ok(_as_lead(service, "status", {}, key))  # the lead looks: what it reads, it has heard
    assert [a["verb"] for a in view["next"]] == ["held"] and "S1 ready" in view["text"]
    assert panes[lead].keys == [missed] and sink.tries == 2 and service.row_fields({"session": lead})["lead"]["stalled"] is None
    night.saw("hold", "held: S1's ready arrived, no wake was typed or handed over, no page")

    # ── the bridge restarts, mid-hold ────────────────────────────────────────────────────────────────────────
    before = _next(view)
    service = _overnight_bridge(tmp_path, clock, panes, sink, mirror, fake)
    view = ok(_as_lead(service, "status", {}, key))
    assert view["run"] == run_id and _next(view) == before == {("held", None)}, "the key and the hold outlived it"
    assert "scope: the whole plan" in view["text"]
    assert service.inbox.source_of(decision) == owner and service.inbox.parked_steps(run_id) == {"S3"}
    assert ok(_as_lead(service, "receipt", {"tell": told["id"]}, key))["receipt"]["now"] == QUEUED
    assert service.runs.merge_mode(service.runs.run(run_id)["lead_identity"]) == "auto"
    note("Keep the old default for one release", plan_path)  # the plan gains a note while the run is held
    night.saw("restart", "after a restart: held NEXT, scope, the inbox row's owner, the parked step, the kept note")

    # ── the operator answers in the inbox while the run is still held ────────────────────────────────────────
    service.inbox.answer(decision, "text", ANSWER, via="test inbox")
    _minutes(service, clock, 30, each=keeps_asking)
    assert panes[lead].keys == [missed] and sink.tries == 2, "still no wake and no page"
    assert [e["kind"] for e in service.runs.unwoken(run_id)] == ["answered"], "the answer waits, unheard"
    # Held, the lead may not advance the run: no spawn, no merge, no end. A close of a step the operator merged is
    # still the lead's: it settles, it does not advance.
    for verb, payload in (("spawn", {"step": "S2", "follow_up": True}), ("merge", {"step": "S1"}), ("end", {})):
        status, body = _as_lead(service, verb, payload, key)
        assert status == 409 and "held since" in body["error"] and "operator: hold for the night" in body["error"], body
    assert fake.gh.merges() == [], "the held merge was never sent"
    s2 = service.runs.step(run_id, "S2")["branch"]
    fake.gh.open_pr(s2, number=8)["state"] = "MERGED"  # the operator merged S2 by hand overnight
    fake.worktree.worker(s2).update(ci="passing", pr_state="merged")
    service.tick()
    closed = ok(_as_lead(service, "close", {"step": "S2"}, key))
    assert closed["merged"] is True and workers["S2"] in fake.killed and service.runs.step(run_id, "S2")["merged"]
    fake.gh.open_pr(s1)  # GitHub's view goes back to S1's open PR
    _minutes(service, clock, int(service.stall_seconds // 60) + 5, each=keeps_asking)
    assert panes[lead].keys == [missed] and sink.tries == 2, "past the stall threshold: no wake and no page"
    assert service.row_fields({"session": lead})["lead"]["stalled"] is None
    night.saw("hold", "held past the threshold: spawn, merge and end refused; S2, merged by hand, still closed")

    # ── the resume is ONE wake ───────────────────────────────────────────────────────────────────────────────
    ok(_as_lead(service, "resume", {"operator_said": "operator: morning, go on"}, key))
    woke = ok(_as_lead(service, "wait", {"waiter": "harness-three", "slice": 0}, key))
    assert woke["event"]["kind"] == "hold_lifted" and "held" not in woke, woke
    ok(_as_lead(service, "wait", {"ack": woke["cursor"]}, key))
    view = ok(_as_lead(service, "status", {}, key))
    since = view["text"].split("NEW SINCE YOUR LAST STATUS", 1)[1]
    assert f"{decision} answered" in since and "the hold was lifted" in since
    assert service.runs.unwoken(run_id) == [] and panes[lead].keys == [missed]
    assert ok(_as_lead(service, "wait", {"waiter": "harness-four", "slice": 0, "first": True}, key))["event"] is None
    night.saw("hold", "the resume was one wake through the wait; status carried all that waited")
    # KNOWN GAP, pinned as it is today so the fix has to change these lines: once the operator answers a blocking
    # escalation, the worker's question stays `escalated`, NEXT names no relay to the worker that asked, and a
    # tell that names the question is refused as a second answer. The lead passes the answer on with a plain tell.
    assert service.runs.question(asked)["state"] == "escalated"
    assert not {v for v in _next(view) if v[1] == "S3"}
    status, refused = _as_lead(service, "tell", {"step": "S3", "text": ANSWER, "question": asked}, key)
    assert status == 409 and "already escalated" in refused["error"], refused
    assert ok(_as_lead(service, "tell", {"step": "S3", "text": ANSWER}, key))["outcome"] == DELIVERED
    assert panes[workers["S3"]].sent[-1].endswith(ANSWER) and service.runs.question(asked)["state"] == "escalated"

    # ── the worker reads every character ─────────────────────────────────────────────────────────────────────
    _row(fake, s4)["state"] = "free"
    service.tick()
    note_line = panes[s4].sent[-1]
    assert note_line.startswith(f'<lead-message from="{lead}" run="{run_id}" step="S4" from="review"/> ')
    assert worker_reads(note_line) == NOTE.encode("utf-8"), "the lead's bytes, final line and all"
    assert ok(_as_lead(service, "receipt", {"tell": told["id"]}, key))["receipt"]["now"] == DELIVERED
    brief_text = ok(service.handle("brief", {}, s4))["text"]
    assert brief_text.count("Read the budget first") == 1 and brief_text.count("Keep the old default for one release") == 1
    night.saw("every character", "S4 got its brief, then the kept note after hold and restart, byte for byte")

    # ── close waits for merge ────────────────────────────────────────────────────────────────────────────────
    assert ("merge", "S1") in _next(view)
    status, refused = _as_lead(service, "close", {"step": "S1"}, key)
    assert status == 409 and refused["code"] == "pr_open", refused
    assert workers["S1"] in {r["session"] for r in fake.rows} and workers["S1"] not in fake.killed, "the worker lives"
    night.saw("close waits", "close on S1's open PR refused under AUTO-MERGE; its worker lived")
    fake.gh.refuse_merge = "Base branch was modified. Review and try the merge again."  # GitHub's passing trouble
    service.bridge.sleep = lambda _seconds: setattr(fake.gh, "refuse_merge", None)
    ok(_as_lead(service, "merge", {"step": "S1"}, key))
    assert len(fake.gh.merges()) == 2 and fake.gh.pr["state"] == "MERGED", "one refusal, one retry, one merge"
    assert ok(_as_lead(service, "close", {"step": "S1"}, key))["merged"] is True and fake.killed == [workers["S2"], workers["S1"]]
    (run,) = service.state_view()["runs"]
    plan = on_disk(plan_path)
    ticked = plan_link.reconcile(plan, run["steps"], now=NOW, today=TODAY)
    assert "plan: 2.1 done · https://github.com/o/r/pull/7" in ticked and plan_doc.step_of(plan, "2.1")["state"] == "done"
    night.saw("close waits", "a transient merge refusal was retried; the close passed and 2.1 ticked on its proof")

    # ── morning ──────────────────────────────────────────────────────────────────────────────────────────────
    assert [e for e in service.runs.history(run_id, 500) if e["kind"] == "stopped"] == [], "no stopped wake all night"
    assert sink.tries == 2 and service.runs.run(run_id)["scope"] == run["scope"]
    text = night.text()
    for private in (QUESTION, ANSWER, NOTE[:40], NOTE[-40:], "tldrack-ops-"):
        assert private not in text
    print(text)


# ── a turn a lead's tell started (watcher.py § LIVE CHILDREN, second paragraph) ──────────────────────────


def told_facts(row_state="free", *, told=7, at=60.0, reported_at=None, **worker):
    row = {"live": True, "state": row_state, "lineage": {"id": WORKER, "parent_id": ID}}
    tell = {"id": told, "at": at} if told else None
    return worker_facts(row, {"stage": "ready", "head": "a" * 40, **worker}, told=tell, reported_at=reported_at)


def settled_before_the_tell(state="reported", **worker):
    """A step past its work (its report already heard) whose last settle was at 50, before any tell."""
    seen = told_facts(told=None, **worker)
    s, events = walk([(50.0, seen)], step(state, observed={**seen, "worker_live": True}))
    assert events == [] and s["observed"]["settled_at"] == 50.0
    return s


def test_a_turn_a_tell_started_on_a_reported_step_wakes_the_lead_once_with_the_tell():
    s = settled_before_the_tell()
    s, events = walk(
        [
            (61.0, told_facts("busy")),
            (66.0, told_facts("free")),
            (66.0 + IDLE_SETTLE_SECONDS - 1, told_facts("free")),
        ],
        s,
    )
    assert events == [], "free shorter than the settle is not done"
    s, events = walk([(66.0 + IDLE_SETTLE_SECONDS, told_facts("free"))], s)
    assert events == [("tell_done", {"tell": "T-7"})]
    assert s["observed"]["told_announced"] == 7
    _, events = walk([(9999.0, told_facts("free")), (99999.0, told_facts("free"))], s)
    assert events == [], "a second identical tick gives none"


@pytest.mark.parametrize("state", ["ready", "published", "reported"])
def test_every_state_past_its_work_hears_the_turn_end(state):
    s = settled_before_the_tell(state)
    _, events = walk([(61.0, told_facts("busy")), (66.0, told_facts("free")), (200.0, told_facts("free"))], s)
    assert kinds(events) == ["tell_done"]


def test_the_same_turn_without_a_tell_gives_none():
    s = settled_before_the_tell()
    _, events = walk(
        [(61.0, told_facts("busy", told=None)), (66.0, told_facts("free", told=None)), (200.0, told_facts("free", told=None))], s
    )
    assert events == []


def test_a_turn_too_short_for_any_tick_is_still_heard():
    """The delivery itself is the proof a turn started: no busy sample is needed."""
    s = settled_before_the_tell()
    s, events = walk([(61.0, told_facts("free")), (61.0 + IDLE_SETTLE_SECONDS - 1, told_facts("free"))], s)
    assert events == [], "the settle counts from the tell, never from the idle before it"
    _, events = walk([(61.0 + IDLE_SETTLE_SECONDS, told_facts("free"))], s)
    assert kinds(events) == ["tell_done"]


def test_a_worker_that_reports_again_gives_no_tell_done():
    s = settled_before_the_tell("ready")
    s, events = walk([(61.0, told_facts("busy")), (66.0, told_facts("free", head="b" * 40))], s)
    assert kinds(events) == ["ready"], "the new head wakes as `ready`"
    _, events = walk([(200.0, told_facts("free", head="b" * 40))], s)
    assert events == []


@pytest.mark.parametrize("at", [60.0, 63.0])
def test_a_report_or_question_recorded_since_the_tell_gives_no_tell_done(at):
    """`reported_at`: a report step's second `ready`, or a question already answered, both recorded after the tell."""
    s = settled_before_the_tell()
    _, events = walk(
        [(61.0, told_facts("busy")), (66.0, told_facts("free", reported_at=at)), (200.0, told_facts("free", reported_at=at))], s
    )
    assert events == []


def test_a_report_before_the_tell_does_not_hide_it():
    s = settled_before_the_tell()
    _, events = walk(
        [
            (61.0, told_facts("busy", reported_at=40.0)),
            (66.0, told_facts("free", reported_at=40.0)),
            (200.0, told_facts("free", reported_at=40.0)),
        ],
        s,
    )
    assert kinds(events) == ["tell_done"]


def test_a_worker_that_asks_gives_no_tell_done():
    s = settled_before_the_tell()
    s, events = walk_asked([(61.0, told_facts("busy")), (66.0, told_facts("free")), (200.0, told_facts("free"))], s)
    assert events == [] and s["observed"]["active"] is False, "the question consumed the latch"


def test_a_working_step_with_a_tell_still_gets_stopped_and_no_tell_done():
    s = settled_before_the_tell("working", stage="implement")
    _, events = walk(
        [
            (61.0, told_facts("busy", stage="implement")),
            (66.0, told_facts("free", stage="implement")),
            (200.0, told_facts("free", stage="implement")),
        ],
        s,
    )
    assert kinds(events) == ["stopped"]


def test_unknown_after_a_restart_starts_the_settle_again_and_the_event_still_fires_once():
    s = settled_before_the_tell()
    s, events = walk(
        [
            (61.0, told_facts("busy")),
            (66.0, told_facts("free")),
            (70.0, told_facts("unknown")),  # a bridge restart: the new StatusStore knows nothing yet
            (75.0, told_facts("free")),
            (75.0 + IDLE_SETTLE_SECONDS - 1, told_facts("free")),
        ],
        s,
    )
    assert events == [], "unknown is a break: the settle starts again"
    s, events = walk([(75.0 + IDLE_SETTLE_SECONDS, told_facts("free")), (9999.0, told_facts("free"))], s)
    assert kinds(events) == ["tell_done"]


def test_an_observed_row_from_before_tell_done_hears_no_old_tell():
    """An `observed` an older bridge wrote has no `settled_at`: every tell delivered before counts as heard."""
    old = {k: v for k, v in told_facts(told=None).items() if k not in ("told", "reported_at")}
    old.update(active=False, active_stage=None, idle_since=None, started=True, seen_at=1.0, never_started=False)
    _, events = walk(
        [(100.0, told_facts("free")), (200.0, told_facts("busy")), (300.0, told_facts("free")), (400.0, told_facts("free"))],
        step("reported", observed=old),
    )
    assert events == []


def test_a_newer_tell_after_one_was_announced_is_heard_too():
    s = settled_before_the_tell()
    s, events = walk([(61.0, told_facts("busy")), (66.0, told_facts("free")), (200.0, told_facts("free"))], s)
    assert kinds(events) == ["tell_done"]
    nine = told_facts("free", told=9, at=290.0)
    _, events = walk([(300.0, told_facts("busy", told=9, at=290.0)), (305.0, nine), (400.0, nine)], s)
    assert events == [("tell_done", {"tell": "T-9"})]


def test_a_reported_worker_told_by_its_lead_wakes_it_with_the_tell_and_the_stall_clock_counts_it(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    session = worker_appears(service, fake, lead, "S1", run_id)
    service.tick()  # the brief goes
    branch = service.runs.step(run_id, "S1")["branch"]
    fake.worktree.worker(branch).update(stage="ready", head=H1)
    clock.now += 5.0
    service.tick()
    assert service.runs.step(run_id, "S1")["state"] == "ready"
    ok(service.handle("status", {}, lead))  # the lead has heard `ready`
    row = next(r for r in fake.rows if r["session"] == session)
    row["state"] = "free"
    clock.now += 60.0
    service.tick()

    answer = ok(service.handle("tell", {"step": "S1", "text": "rename the flag"}, lead))
    assert answer["outcome"] == DELIVERED
    for state, seconds in (("busy", 5.0), ("free", 5.0), ("free", IDLE_SETTLE_SECONDS), ("free", 60.0)):
        row["state"] = state
        clock.now += seconds
        service.tick()
    done = [e for e in service.runs.history(run_id, 500) if e["kind"] == "tell_done"]
    assert [(e["step_id"], e["detail"]) for e in done] == [("S1", {"tell": answer["id"]})]
    assert done[0]["wakes"], "tell_done wakes"
    assert done[0]["id"] in {e["id"] for e in service.runs.unwoken(run_id)} or done[0]["woken_at"], (
        "an unheard tell_done is what the stall clock reads (lead/stall.py: every event in WAKING)"
    )
    assert "S1 finished the turn your tell " + answer["id"] + " started" in "\n".join(t for _, t in fake.typed)
