"""The dead end a tell used to leave, replayed end to end over the real service and fakes.

A report step's worker saved its report from a file in its worktree and left a second, stray file behind. The
close is refused for the stray file alone (lead/close.py § A SAVED REPORT'S OWN COPY), so the lead tells the worker
to remove it and arms its wait. The worker's turn ends in silence: before `tell_done` (lead/watcher.py § LIVE
CHILDREN) nothing woke the lead, and the run sat. Here the armed wait hands over `tell_done`, `lead status` reads
`close`, the close succeeds and the plan step ticks; the second case restarts the bridge mid-turn.
"""

from __future__ import annotations

from pathlib import Path

from lead_fakes import FakeGit, build, launch_and_start, ok, worker_appears
from test_lead_plan import base, tick_plan
from test_lead_tells import told
from tldrack.lead.tells import DELIVERED
from tldrack.lead.watcher import IDLE_SETTLE_SECONDS

REPORT = "what the gate showed\n"
STRAY = "scratch.txt"
COPY = "notes/report.md"


class TreeGit(FakeGit):
    """`git status` read off the worktree's own files: every file in a fresh tree is untracked."""

    def __call__(self, argv: list[str]) -> tuple[int, str]:
        if argv[:2] == ["git", "-C"] and argv[3:5] in (["status", "--porcelain"], ["status", "--porcelain=v2"]):
            self.calls.append(list(argv))
            tree = Path(argv[2])
            files = sorted(p.relative_to(tree).as_posix() for p in tree.rglob("*") if p.is_file())
            if argv[4] == "--porcelain":
                return 0, "\n".join(f"?? {f}" for f in files)
            return 0, "".join(f"? {f}\0" for f in files)
        return super().__call__(argv)


def next_of(service, lead) -> list[tuple[str, str]]:
    return [(a["verb"], a["why"]) for a in ok(service.handle("status", {}, lead))["next"] if a["step"] == "S1"]


def restarted(tmp_path, fake, clock):
    """A new bridge on the same rack.sqlite; tmux, the worker and its tree outlive it."""
    rebuilt, _, _ = build(tmp_path, clock)
    rebuilt.bridge, rebuilt.fake = fake.bridge(), fake
    return rebuilt


def reported_with_a_stray(tmp_path):
    """Report step S1 (plan step 2.1): its worker saved the report from a file in its tree and left a stray file."""
    service, fake, clock = build(tmp_path)
    fake.git = TreeGit()
    service.bridge = fake.bridge()
    lead, run_id = launch_and_start(service, fake, steps=())
    step = {"id": "S1", "title": "Read the gate", "brief": "b", "plan_step": "2.1", "kind": "report"}
    ok(service.handle("step", step, lead))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    service.tick()  # the brief goes
    tree = Path(fake.worktree.trees[service.runs.step(run_id, "S1")["branch"]]["path"])
    (tree / COPY).parent.mkdir(parents=True)
    (tree / COPY).write_text(REPORT, encoding="utf-8")
    (tree / STRAY).write_text("x", encoding="utf-8")
    ok(service.handle("report", {"text": REPORT}, worker))  # what `lead report notes/report.md` sends
    row = next(r for r in fake.rows if r["session"] == worker)
    row["state"] = "free"
    clock.now += 60.0
    service.tick()
    assert service.runs.step(run_id, "S1")["state"] == "reported"
    return service, fake, clock, lead, run_id, row, tree


def told_to_clean(service, lead, run_id):
    """`lead status` names the stray file only; the lead arms its wait, then tells. Returns (wait, tell id)."""
    assert next_of(service, lead) == [("tell", f"close would be refused: 1 untracked ({STRAY})")]
    text = ok(service.handle("status", {}, lead))["text"]
    assert STRAY in text and COPY not in text and "close S1" not in text
    cursor = service.runs.history(run_id, 1)[0]["id"]
    wait = {"waiter": "after-report", "slice": 0, "after": cursor}
    assert ok(service.handle("wait", {**wait, "first": True}, lead))["event"] is None, "armed, nothing new yet"
    _, answer = told(service, lead, {"step": "S1", "text": f"remove {STRAY}, then stop"})
    assert answer["outcome"] == DELIVERED
    assert service.runs.next_wake(run_id, cursor) is None, "`told` never wakes the lead that sent it"
    return wait, answer["id"]


def turn(service, row, clock, state, seconds=5.0):
    row["state"] = state
    clock.now += seconds
    service.tick()


def heard_and_closed(service, lead, run_id, wait, tell):
    """The armed wait hands over `tell_done`, NEXT reads `close`, the close lands and plan step 2.1 ticks."""
    wake = ok(service.handle("wait", wait, lead))
    assert wake["event"] is not None and wake["event"]["kind"] == "tell_done", wake
    assert wake["event"]["detail"] == {"tell": tell}
    assert f"S1 finished the turn your tell {tell} started" in wake["text"]
    assert next_of(service, lead) == [("close", "report saved")]
    assert ok(service.handle("close", {"step": "S1"}, lead))["delivered"] == "report"
    assert tick_plan(service, base())[-1].startswith("plan: 2.1 done · ")
    kinds = [e["kind"] for e in service.runs.history(run_id, 200)]
    assert kinds.count("tell_done") == 1 and "stopped" not in kinds


def test_a_tell_to_a_reported_worker_wakes_the_lead_and_the_close_lands(tmp_path):
    service, fake, clock, lead, run_id, row, tree = reported_with_a_stray(tmp_path)
    wait, tell = told_to_clean(service, lead, run_id)
    turn(service, row, clock, "busy")
    (tree / STRAY).unlink()
    for state, seconds in (("free", 5.0), ("free", IDLE_SETTLE_SECONDS)):
        turn(service, row, clock, state, seconds)
    heard_and_closed(service, lead, run_id, wait, tell)


def test_a_bridge_restart_between_the_tell_and_the_worker_going_free_still_wakes_once(tmp_path):
    service, fake, clock, lead, run_id, row, tree = reported_with_a_stray(tmp_path)
    wait, tell = told_to_clean(service, lead, run_id)
    turn(service, row, clock, "busy")
    rebuilt = restarted(tmp_path, fake, clock)
    turn(rebuilt, row, clock, "unknown")  # a restarted bridge has heard no hook yet
    turn(rebuilt, row, clock, "busy")
    (tree / STRAY).unlink()
    for state, seconds in (("free", 5.0), ("free", IDLE_SETTLE_SECONDS), ("free", 60.0)):
        turn(rebuilt, row, clock, state, seconds)
    heard_and_closed(rebuilt, lead, run_id, wait, tell)
