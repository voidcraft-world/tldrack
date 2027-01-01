"""A lead's way out of a worker that never ran a turn: `lead nudge`, `lead abandon` and `lead spawn --respawn`
on a LIVE worker (lead/service.py § A WORKER THAT NEVER RAN A TURN).

The shape every test starts from: the brief went into the worker's pane and was never submitted, so the
worker sits free with no turn, no commit and nothing reported, two minutes and more after it appeared.
"""

from __future__ import annotations

import textwrap
import uuid
from pathlib import Path

import pytest
from lead_fakes import CLAUDE_BOX, H1, MAIN, build, launch_and_start, ok, worker_appears

from tldrack.lead import brief
from tldrack.lead.watcher import NEVER_STARTED_SECONDS
from tldrack.pane_typist import TYPED_UNSEEN, UNSUBMITTED, PaneTypist

GREY = "\x1b[38;5;244m"


def drafted(text: str) -> str:
    """Claude's input box holding `text`, unscrolled."""
    return f"────────────────\n❯ {text}\n────────────────\n"


def scrolled(text: str) -> str:
    """Claude's input box once a long draft has scrolled it: the top rule says how much is hidden, and only
    the draft's last rows show."""
    rows = textwrap.wrap(text, 40)
    shown = rows[-3:]
    top = f"{GREY}{'─' * 10} ↑ {len(rows) - len(shown)} more {'─' * 20}\x1b[39m"
    return "\n".join(["⏺ Ready.", "", top, *(f"  {row}" for row in shown), f"{GREY}{'─' * 40}\x1b[39m"]) + "\n"


def unstarted(tmp_path: Path, steps=("S1", "S2"), *, wait: bool = True):
    """A run whose workers all appeared, got their brief typed, and never ran a turn."""
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=steps)
    for step_id in steps:
        ok(service.handle("spawn", {"step": step_id}, lead))
    sessions = {step_id: worker_appears(service, fake, lead, step_id, run_id) for step_id in steps}
    fake.closings.update(dict.fromkeys(sessions.values()))  # no reply in any transcript
    fake.git.head = MAIN  # every worktree still at the commit it was cut from
    if wait:
        clock.now += NEVER_STARTED_SECONDS + 1
        service.tick()
    return service, fake, clock, lead, run_id, sessions


def row_of(fake, session: str) -> dict:
    return next(r for r in fake.rows if r["session"] == session)


def refusal(result) -> str:
    status, body = result
    assert status == 409, body
    return body["error"]


# ── abandon: refused unless the bridge proves the worker never ran ───────────────


def test_abandon_refuses_a_live_worker_that_was_prompted(tmp_path):
    service, fake, _clock, lead, _run, sessions = unstarted(tmp_path)
    row_of(fake, sessions["S1"])["prompted"] = True
    why = refusal(service.handle("abandon", {"step": "S1", "reason": "never started"}, lead))
    assert "prompted" in why and fake.killed == []
    assert service.runs.step(_run, "S1")["state"] == "working"


def test_abandon_refuses_a_live_worker_with_a_commit(tmp_path):
    service, fake, _clock, lead, _run, _sessions = unstarted(tmp_path)
    fake.git.head = H1
    why = refusal(service.handle("abandon", {"step": "S1", "reason": "never started"}, lead))
    assert "it has a commit" in why and fake.killed == []


def test_abandon_refuses_a_live_worker_with_a_pull_request(tmp_path):
    service, fake, _clock, lead, run_id, _sessions = unstarted(tmp_path)
    fake.worktree.worker(service.runs.step(run_id, "S1")["branch"])["pr_url"] = "https://github.com/o/r/pull/9"
    why = refusal(service.handle("abandon", {"step": "S1", "reason": "never started"}, lead))
    assert "pull request" in why and fake.killed == []


def test_abandon_refuses_a_live_worker_with_an_open_question(tmp_path):
    service, fake, _clock, lead, _run, sessions = unstarted(tmp_path)
    ok(service.handle("ask", {"text": "which port?", "blocking": True}, sessions["S1"]))
    why = refusal(service.handle("abandon", {"step": "S1", "reason": "never started"}, lead))
    assert "open question" in why and fake.killed == []


def test_abandon_refuses_a_worker_up_under_the_alarm(tmp_path):
    """A TUI that is slow is not a TUI that lost its brief: the watcher's own two minutes first."""
    service, fake, _clock, lead, _run, _sessions = unstarted(tmp_path, wait=False)
    why = refusal(service.handle("abandon", {"step": "S1", "reason": "never started"}, lead))
    assert "give it time" in why and fake.killed == []


def test_abandon_refuses_a_pane_drawing_a_running_turn(tmp_path):
    service, fake, _clock, lead, _run, sessions = unstarted(tmp_path)
    fake.panes[sessions["S1"]] = "✻ Thinking… (12s · esc to interrupt)\n" + CLAUDE_BOX
    why = refusal(service.handle("abandon", {"step": "S1", "reason": "never started"}, lead))
    assert "running turn" in why and fake.killed == []


def test_abandon_kills_only_the_unstarted_worker_and_keeps_its_tree_and_branch(tmp_path):
    service, fake, _clock, lead, run_id, sessions = unstarted(tmp_path)
    step = service.runs.step(run_id, "S1")
    tree = Path(fake.worktree.trees[step["branch"]]["path"])
    before = list(fake.worktree.calls)

    body = ok(service.handle("abandon", {"step": "S1", "reason": "its brief never went"}, lead))

    assert body["killed"] == sessions["S1"] and fake.killed == [sessions["S1"]], "that one session, through the ✕'s kill"
    assert sessions["S2"] in {r["session"] for r in fake.rows}, "the other worker is untouched"
    assert service.runs.step(run_id, "S1")["state"] == "abandoned"
    kinds = [e["kind"] for e in service.runs.history(run_id, 200) if e["step_id"] == "S1"]
    assert "killed_unstarted" in kinds and kinds[-1] == "abandoned"
    # Cleanup is the operator's button: the one plugin write tells the task group, and no git call touches the tree or the branch.
    assert tree.is_dir() and step["branch"] in fake.worktree.trees
    assert [c for c in fake.worktree.calls[len(before) :] if c[0] == "POST"] == [("POST", "/group-control", "repo-1")]
    assert not [argv for argv in fake.git.calls if {"branch", "worktree", "push", "reset", "clean"} & set(argv)]
    assert service.typist.pending(sessions["S1"]) == [], "nothing waits for a session that is gone"


def test_abandon_refuses_a_worker_whose_transcript_holds_a_reply(tmp_path):
    service, fake, _clock, lead, _run, sessions = unstarted(tmp_path)
    fake.closings[sessions["S1"]] = "I read the brief; starting on the verb now."
    why = refusal(service.handle("abandon", {"step": "S1", "reason": "never started"}, lead))
    assert "transcript" in why and fake.killed == []


def test_a_worker_that_worked_before_a_restart_is_never_killable(tmp_path):
    """A restart forgets `prompted` and the transcript reading. A worker that ran a turn and committed nothing
    (a research turn) then looks unstarted on the row alone: the persisted `started` keeps it alive."""
    service, fake, clock, lead, run_id, sessions = unstarted(tmp_path, steps=("S1",), wait=False)
    row = row_of(fake, sessions["S1"])
    row.update(state="busy", prompted=True)
    service.tick()
    row["state"] = "free"
    service.tick()
    rebuilt, _, _ = build(tmp_path, clock)  # same rack.sqlite, a new service
    rebuilt.bridge, rebuilt.fake = service.bridge, service.fake
    row.pop("prompted")  # the new bridge's StatusStore never saw the turn
    clock.now += NEVER_STARTED_SECONDS * 10
    rebuilt.tick()
    for verb, payload in (("abandon", {"step": "S1", "reason": "looks idle"}), ("spawn", {"step": "S1", "respawn": True})):
        assert "the watcher saw it run a turn" in refusal(rebuilt.handle(verb, payload, lead))
    assert fake.killed == [] and rebuilt.runs.step(run_id, "S1")["state"] == "working"


def test_abandon_never_kills_another_agent_wearing_the_name(tmp_path):
    """The name came back on an agent that is not this run's worker: the step ends, that agent lives."""
    service, fake, _clock, lead, run_id, sessions = unstarted(tmp_path)
    fake.row(sessions["S1"], str(uuid.uuid4()))
    ok(service.handle("abandon", {"step": "S1", "reason": "gone"}, lead))
    assert fake.killed == [] and service.runs.step(run_id, "S1")["state"] == "abandoned"


# ── spawn --respawn ───────────────────────────────────────────────────────────────


def test_respawn_replaces_an_unstarted_worker_in_the_same_worktree(tmp_path):
    service, fake, _clock, lead, run_id, sessions = unstarted(tmp_path)
    creates = len(fake.worktree.creates)
    body = ok(service.handle("spawn", {"step": "S1", "respawn": True}, lead))
    assert body["respawn"] is True and fake.killed == [sessions["S1"]]
    assert fake.worktree.creates[creates:] and fake.worktree.creates[-1]["existing"] is True, "the same worktree"
    step = service.runs.step(run_id, "S1")
    assert step["state"] == "spawning" and step["attempts"] == 2
    assert [i["kind"] for i in service.typist.pending(sessions["S1"])] == ["brief"], "one fresh brief waits"


def test_respawn_refuses_a_worker_that_ran_a_turn(tmp_path):
    service, fake, _clock, lead, run_id, sessions = unstarted(tmp_path)
    row_of(fake, sessions["S1"])["state"] = "busy"
    why = refusal(service.handle("spawn", {"step": "S1", "respawn": True}, lead))
    assert "a turn ran" in why and fake.killed == [] and service.runs.step(run_id, "S1")["state"] == "working"


def test_next_offers_respawn_for_a_worker_that_never_started_with_no_brief_typed(tmp_path):
    service, _fake, _clock, lead, _run, _sessions = unstarted(tmp_path, steps=("S1",))
    status = ok(service.handle("status", {}, lead))
    assert [a["verb"] for a in status["next"] if a["step"] == "S1"] == ["spawn --respawn"]


def test_a_plain_spawn_on_a_live_worker_points_at_nudge(tmp_path):
    service, _fake, _clock, lead, _run, _sessions = unstarted(tmp_path)
    assert "lead nudge" in refusal(service.handle("spawn", {"step": "S1", "follow_up": True}, lead))


# ── nudge ────────────────────────────────────────────────────────────────────────


def test_nudge_presses_nothing_when_the_brief_is_not_in_the_box(tmp_path):
    service, fake, _clock, lead, _run, sessions = unstarted(tmp_path)
    for pane in (CLAUDE_BOX, drafted("the operator's own half-typed line")):
        fake.panes[sessions["S1"]] = pane
        status, body = service.handle("nudge", {"step": "S1"}, lead)
        assert status == 409 and body["code"] == "not_in_input", body
    assert fake.enters == []


def test_nudge_enters_a_settled_brief_still_sitting_scrolled_in_the_box(tmp_path):
    """The typist called the brief delivered and never pressed again; the pane still shows it."""
    service, fake, _clock, lead, run_id, sessions = unstarted(tmp_path)
    session = sessions["S1"]
    text = next(t for s, t in fake.typed if s == session)
    fake.panes[session] = scrolled(text)
    fake.pane_after_enter[session] = CLAUDE_BOX
    body = ok(service.handle("nudge", {"step": "S1"}, lead))
    assert body["submitted"] is True and fake.enters == [session]
    assert any(e["kind"] == "nudged" for e in service.runs.history(run_id, 200))


def test_nudge_refuses_a_worker_that_ran_a_turn(tmp_path):
    service, fake, _clock, lead, _run, sessions = unstarted(tmp_path)
    row_of(fake, sessions["S1"])["prompted"] = True
    assert "lead tell" in refusal(service.handle("nudge", {"step": "S1"}, lead))
    assert fake.enters == []


@pytest.fixture
def typed_unsent(tmp_path):
    """The typist typed the brief, and the last look found it neither sent nor in the box."""
    service, fake, clock = build(tmp_path)
    keys: list[list[str]] = []

    def tmux(argv: list[str]) -> bool:
        keys.append(argv)
        if argv[-1] == "Enter":
            fake.panes[argv[3].strip("=:")] = CLAUDE_BOX
        return True

    service.typist = PaneTypist(
        service.runs.db,
        capture=lambda s: fake.panes.get(s),
        clock=clock,
        send=lambda s, cli, text: fake.typed.append((s, text)) or UNSUBMITTED,
        run=tmux,
        sleep=lambda seconds: None,
    )
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    session = worker_appears(service, fake, lead, "S1", run_id)
    service.tick()
    assert service.typist.pending(session)[0]["hold"] == TYPED_UNSEEN
    return service, fake, lead, session, keys, clock


def test_nudge_hands_a_waiting_brief_to_the_typist_on_a_sighting(typed_unsent):
    service, fake, lead, session, keys, _clock = typed_unsent
    fake.panes[session] = scrolled(service.typist.pending(session)[0]["text"])
    body = ok(service.handle("nudge", {"step": "S1"}, lead))
    assert body["submitted"] is True and [argv[-1] for argv in keys] == ["Enter"]
    assert service.typist.pending(session) == [], "the typist settled its own line"


def test_nudge_leaves_a_waiting_brief_alone_without_a_sighting(typed_unsent):
    service, _fake, lead, session, keys, _clock = typed_unsent
    status, body = service.handle("nudge", {"step": "S1"}, lead)
    assert status == 409 and TYPED_UNSEEN in body["error"] and keys == []


def test_next_offers_nudge_for_a_brief_typed_and_not_submitted(typed_unsent):
    service, _fake, lead, _session, _keys, clock = typed_unsent
    clock.now += NEVER_STARTED_SECONDS + 1
    service.tick()
    status = ok(service.handle("status", {}, lead))
    assert [a["verb"] for a in status["next"] if a["step"] == "S1"] == ["nudge"], "never a tell behind the brief"


# ── the wake names the same verb as NEXT ───────────────────────────────────────


def test_the_wake_names_nudge_for_a_typed_brief_and_respawn_otherwise():
    typed = brief.wake_line("R1", [{"kind": "never_started", "step_id": "S1", "detail": {"hold": UNSUBMITTED}}])
    assert "`tldrack lead nudge S1`" in typed and "tell" not in typed
    idle = brief.wake_line("R1", [{"kind": "never_started", "step_id": "S2", "detail": {}}])
    assert "`tldrack lead spawn S2 --respawn`" in idle and "abandon" in idle and "tell" not in idle


def test_the_lead_is_woken_with_the_way_out(tmp_path):
    _service, fake, _clock, lead, _run, _sessions = unstarted(tmp_path, steps=("S1",))
    (wake,) = [text for name, text in fake.typed if name == lead and "never started" in text]
    assert "spawn S1 --respawn" in wake


@pytest.mark.parametrize("verb", ["respawn", "abandon"])
def test_a_killed_workers_brief_left_in_its_input_goes_with_it(typed_unsent, verb):
    """Its pane is gone, so the typed brief goes too (`typed_too`): kept, it would wait a day and hold the
    respawn's new brief behind it."""
    service, fake, lead, session, _keys, clock = typed_unsent
    old = service.typist.pending(session)[0]
    assert old["typed_at"] is not None, "the keys went in: no plain drop takes it"
    fake.closings[session] = None
    fake.git.head = MAIN
    clock.now += NEVER_STARTED_SECONDS + 1
    service.tick()
    if verb == "respawn":
        ok(service.handle("spawn", {"step": "S1", "respawn": True}, lead))
    else:
        ok(service.handle("abandon", {"step": "S1", "reason": "never started"}, lead))
    assert fake.killed == [session]
    assert service.typist.line(old["id"])["dropped"].startswith(f"its worker was killed by {verb}")
    fresh = service.typist.pending(session)
    assert [i["kind"] for i in fresh] == (["brief"] if verb == "respawn" else []), "nothing old waits ahead"
