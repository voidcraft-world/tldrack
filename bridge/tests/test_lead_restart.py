"""Restart: end the lead mid-run, start a fresh one on the same run, and it resumes without
re-spawning a finished step — because the run lives in rack.sqlite, not in the lead's conversation."""

import json
import stat
import subprocess
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

import pytest
from click.testing import CliRunner

from dev_page import DEV_SETTINGS
from lead_fakes import CLAUDE_BOX, FakeBridge, OpenGate, build, worker_appears, launch_and_start, ok, publish
from tldrack import mission_cli
from tldrack.decision_secret import DecisionSecret
from tldrack.icons import SessionIconStore
from tldrack.lead import cli as lead_cli
from tldrack.lead import keys, stall
from tldrack.lead.runs import LeadError
from tldrack.lead.service import REKEY_GRANT_SECONDS, WAIT_ARMED_SECONDS, WAIT_GRACE_SECONDS, LeadService
from tldrack.main import ShutdownControl, StatusStore, build_status_handler
from tldrack.mission_cli import BridgeRefused, BridgeUnreachable, MissingRoute, TmuxSilent
from tldrack.mission_cli import call as mission_call
from tldrack.models import SessionModelStore
from tldrack.profiles import Profile, ProfileRegistry
from tldrack.rack_db import RackDb
from tldrack.snapshot import PaneSessionCache


def test_a_fresh_lead_resumes_without_respawning_finished_steps(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1", "S2", "S3", "S4", "S5"), parallel=3)
    identity = service.runs.run(run_id)["lead_identity"]

    # S1 and S2 ship and close; S3 is working; S4 and S5 have not started.
    for sid in ("S1", "S2"):
        ok(service.handle("spawn", {"step": sid}, lead))
        worker_appears(service, fake, lead, sid, run_id)
        publish(fake, service.runs.step(run_id, sid)["branch"])
        service.tick()
        ok(service.handle("close", {"step": sid}, lead))
    ok(service.handle("spawn", {"step": "S3"}, lead))
    s3_worker = worker_appears(service, fake, lead, "S3", run_id)
    service.handle("status", {}, lead)  # the old lead read everything up to here
    spawns_before = len(fake.worktree.creates)
    publish(fake, service.runs.step(run_id, "S3")["branch"], ci="pending")  # S3 reports ready while nobody leads
    fake.worktree.worker(service.runs.step(run_id, "S3")["branch"]).update(pr_url=None, pr_head=None)

    # The lead dies mid-run.
    typed_before = len(fake.typed)
    fake.drop(lead)
    service.tick()
    view = service.state_view()["runs"][0]
    assert view["lead_live"] is False, "AGENT RACK › LEAD offers RESUME"
    assert len(fake.typed) == typed_before, "nobody to wake: the events wait in the store"

    # RESUME: a fresh lead, wearing the run's identity, so the workers are still its children.
    resumed = ok(service.handle("launch", {"profile": "a", "resume": run_id}, None))
    assert resumed["run"] == run_id and resumed["session"] != lead
    assert fake.spawned[-1]["lineage"]["id"] == identity
    assert "Resume LEAD run" in fake.spawned[-1]["prompt"]
    status, body = service.handle("launch", {"profile": "a", "resume": run_id}, None)
    assert status == 409, "a second live lead for one run is refused"

    new_lead = resumed["session"]
    status_body = ok(service.handle("status", {}, new_lead))
    nxt = [(a["verb"], a["step"]) for a in status_body["next"]]
    assert ("spawn", "S4") in nxt and ("spawn", "S5") in nxt
    assert not any(step in ("S1", "S2", "S3") and verb.startswith("spawn") for verb, step in nxt)
    assert "S3 ready" in status_body["text"], "what happened while nobody led is waiting in status"
    assert "S3 ready" not in ok(service.handle("status", {}, new_lead))["text"], "and is printed once"

    for sid in ("S1", "S2", "S3"):
        status, body = service.handle("spawn", {"step": sid}, new_lead)
        assert status == 409, (sid, body)
    assert len(fake.worktree.creates) == spawns_before, "nothing finished or live was spawned again"
    ok(service.handle("spawn", {"step": "S4"}, new_lead))
    ok(service.handle("spawn", {"step": "S5"}, new_lead))
    status, body = service.handle("spawn", {"step": "S4"}, new_lead)
    assert status == 409, "a spawn in flight cannot be claimed twice"
    assert service.role_of(s3_worker) == ("worker", run_id, "S3")
    # Before the first tick of a restarted bridge the runs alone say who is a worker.
    lineage = service.runs.step(run_id, "S3")["worker_lineage"]
    service._roles = {}
    assert service.is_worker(s3_worker, lineage) and not service.is_worker(new_lead, identity)
    assert not service.is_worker(s3_worker, None)


def test_adopt_lets_a_fresh_lead_take_an_orphaned_run(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    fake.drop(lead)
    fresh = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    status = ok(service.handle("status", {}, fresh))
    assert status["run"] is None and status["orphans"] == [run_id]
    ok(service.handle("adopt", {"run": run_id}, fresh))
    assert ok(service.handle("status", {}, fresh))["run"] == run_id
    other = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    assert service.handle("adopt", {"run": run_id}, other)[0] == 409, "the run has a live lead again"


# ── the script runner trial (lead/runs.py § THE SCRIPT RUNNER TRIAL) ──────────────────────────────────────


def no_lead_left(service, fake, tmp_path) -> None:
    """A refused launch started nothing and left no key, no lead record and no key file behind."""
    assert fake.spawned == []
    with service.runs.db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM lead_keys").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM lead_sessions").fetchone()[0] == 0
    assert list((tmp_path / "lead-keys").glob("*")) == []


def test_a_lead_launched_into_the_trial_is_spawned_opted_in_and_its_run_remembers_it(tmp_path):
    service, fake, _ = build(tmp_path)
    fake.runner_switch = True
    body = ok(service.handle("launch", {"profile": "auto", "runner_trial": True}, None))
    assert body["runner_trial"] is True and fake.spawned[0]["runner_trial"] is True
    run_id = ok(service.handle("start", {"title": "T", "plan_text": "# plan"}, body["session"]))["run"]
    assert service.runs.runner_trial(service.runs.run(run_id)["lead_identity"]) is True
    plain = ok(service.handle("launch", {"profile": "auto"}, None))
    assert "runner_trial" not in plain and "runner_trial" not in fake.spawned[1], "no opt-in is ever a default"
    assert ok(service.handle("launch", {"profile": "auto", "runner_trial": False}, None)).get("runner_trial") is None


def test_with_the_switch_off_a_trial_launch_is_refused_in_the_spawns_words_and_starts_nothing(tmp_path):
    service, fake, _ = build(tmp_path)
    status, body = service.handle("launch", {"profile": "auto", "runner_trial": True}, None)
    assert (status, body["error"]) == (400, "the script runner is off for this rack: switch it on in Settings first")
    no_lead_left(service, fake, tmp_path)


@pytest.mark.parametrize("value", ["yes", 1, None, {}])
def test_a_launch_takes_the_opt_in_as_a_boolean_only(tmp_path, value):
    service, fake, _ = build(tmp_path)
    fake.runner_switch = True
    status, body = service.handle("launch", {"profile": "auto", "runner_trial": value}, None)
    assert status == 400 and body["error"] == "runner_trial must be true or false"
    no_lead_left(service, fake, tmp_path)


def test_a_worker_of_a_trial_lead_is_never_opted_in(tmp_path):
    """trial.py: an opt-in is never given by its parent. Changing this is a decision, not a side effect."""
    service, fake, _ = build(tmp_path)
    fake.runner_switch = True
    lead = ok(service.handle("launch", {"profile": "auto", "runner_trial": True}, None))["session"]
    ok(service.handle("start", {"title": "T", "plan_text": "# plan"}, lead))
    ok(service.handle("step", {"steps": [{"id": "S1", "title": "step S1", "brief": "do it"}]}, lead))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    [create] = fake.worktree.creates
    assert "runner_trial" not in create and create["parent_session"] == lead


@pytest.mark.parametrize("trial", [True, False])
def test_a_resume_launches_the_new_lead_in_the_arm_its_run_was_launched_in(tmp_path, trial):
    service, fake, _ = build(tmp_path)
    fake.runner_switch = True
    lead = ok(service.handle("launch", {"profile": "auto", "runner_trial": trial}, None))["session"]
    run_id = ok(service.handle("start", {"title": "T", "plan_text": "# plan"}, lead))["run"]
    identity = service.runs.run(run_id)["lead_identity"]
    fake.drop(lead)
    resumed = ok(service.handle("launch", {"profile": "auto", "resume": run_id}, None))
    assert resumed.get("runner_trial", False) is trial and fake.spawned[-1].get("runner_trial", False) is trial
    assert fake.spawned[-1]["lineage"]["id"] == identity, "stamped under the run's own identity"
    assert service.runs.runner_trial(identity) is trial
    # Asking for the other arm is refused, never applied: a run never changes arm.
    fake.drop(resumed["session"])
    status, body = service.handle("launch", {"profile": "auto", "resume": run_id, "runner_trial": not trial}, None)
    assert status == 400 and "never changes arm" in body["error"]
    ok(service.handle("launch", {"profile": "auto", "resume": run_id, "runner_trial": trial}, None))


def test_a_resume_of_a_trial_run_while_the_switch_is_off_is_refused_and_keeps_the_old_key(tmp_path):
    service, fake, _ = build(tmp_path)
    fake.runner_switch = True
    lead = ok(service.handle("launch", {"profile": "auto", "runner_trial": True}, None))["session"]
    run_id = ok(service.handle("start", {"title": "T", "plan_text": "# plan"}, lead))["run"]
    old_key = service.key_in(lead)
    fake.drop(lead)
    fake.runner_switch = False
    spawned = len(fake.spawned)
    status, body = service.handle("launch", {"profile": "auto", "resume": run_id}, None)
    assert status == 400 and body["error"].endswith("the script runner is off for this rack: switch it on in Settings first")
    assert run_id in body["error"] and len(fake.spawned) == spawned, "no lead started outside the trial"
    assert service.key_identity(old_key) == service.runs.run(run_id)["lead_identity"], "nothing was re-issued"
    fake.runner_switch = True
    assert ok(service.handle("launch", {"profile": "auto", "resume": run_id}, None))["runner_trial"] is True


def test_an_adoption_never_carries_a_run_across_arms(tmp_path):
    service, fake, _ = build(tmp_path)
    fake.runner_switch = True
    # A trial run, orphaned: a plain lead may not adopt it.
    lead = ok(service.handle("launch", {"profile": "auto", "runner_trial": True}, None))["session"]
    trial_run = ok(service.handle("start", {"title": "T", "plan_text": "# plan"}, lead))["run"]
    fake.drop(lead)
    plain = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    status, body = service.handle("adopt", {"run": trial_run}, plain)
    assert status == 409 and "RESUME it from the rack" in body["error"]
    # A plain run, orphaned: a trial lead may not adopt it (its stamp is bound to the lineage adopt replaces).
    plain_run = ok(service.handle("start", {"title": "P", "plan_text": "# plan"}, plain))["run"]
    fake.drop(plain)
    trial_lead = ok(service.handle("launch", {"profile": "auto", "runner_trial": True}, None))["session"]
    status, body = service.handle("adopt", {"run": plain_run}, trial_lead)
    assert status == 409 and f"RESUME {plain_run}" in body["error"]
    assert service.runs.run(plain_run)["lead_session"] == plain and service.runs.run(trial_run)["lead_session"] == lead


# ── a lead's key (lead/keys.py): the authority that follows the conversation, not the pane ─────────────────


def raw(service, verb, payload, session, key, pane=None):
    """The service exactly as main.py reaches it: the named session, the header's key and the pane its
    `X-VC-Pane` resolved to (`(pane, session)` or None), nothing filled in."""
    return LeadService.handle(service, verb, payload, session, key, pane)


def at(session):
    """The pane main.py resolves for a session in these tests' fakes."""
    return (f"%{session}", session)


def legacy(service, fake, lead):
    """Make `lead` look launched before the `lead_keys` table existed: no key row, no key file."""
    with service.keys.db.write() as conn:
        conn.execute("DELETE FROM lead_keys")
    keys.key_file(service.keys.directory, fake.conversations[lead]).unlink()


def test_a_launch_binds_a_private_key_to_the_conversation_it_starts(tmp_path):
    service, fake, _ = build(tmp_path)
    lead = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    launched = fake.spawned[-1]
    conversation = fake.conversations[lead]
    assert keys.conversation_ok(conversation), "the launch names the conversation Claude starts with"
    file = keys.key_file(service.keys.directory, conversation)
    assert stat.S_IMODE(file.stat().st_mode) == 0o600 and stat.S_IMODE(service.keys.directory.stat().st_mode) == 0o700
    token = keys.read_key(service.keys.directory, conversation)
    assert service.keys.identity_for(token) == launched["lineage"]["id"]
    assert conversation not in file.name, "the directory names no conversation"
    assert token not in launched["prompt"] and conversation not in launched["prompt"]
    with service.keys.db.read() as conn:
        assert token not in json.dumps([dict(r) for r in conn.execute("SELECT * FROM lead_keys")]), "a digest only"


def test_a_resumed_lead_reads_its_own_run_outside_tmux(tmp_path):
    """The done-when: the lead's conversation moved to a host with no pane; its key still names its run."""
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    key = service.key_in(lead)
    fake.drop(lead)  # the pane is gone: the conversation runs in another host now
    status, body = raw(service, "status", {}, None, key)
    assert status == 200 and body["run"] == run_id, body
    assert ok(raw(service, "whoami", {}, None, key)) == {"ok": True, "run": run_id, "title": "T", "session": None}
    ok(raw(service, "cap", {"parallel": 2}, None, key))
    assert service.runs.run(run_id)["parallel_max"] == 2


def test_a_pane_name_alone_is_no_leads_authority(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    for verb, payload in (("status", {}), ("cap", {"parallel": 1}), ("end", {}), ("whoami", {})):
        for pane in (None, at(lead)):
            status, body = raw(service, verb, payload, lead, None, pane)
            assert status == 403 and body["code"] == keys.NO_KEY and "REKEY" in body["error"], (verb, body)
    status, body = raw(service, "status", {}, lead, "x" * 43, at(lead))
    assert status == 403 and "not current" in body["error"] and "x" * 43 not in body["error"]
    assert service.runs.run(run_id)["parallel_max"] == 3 and service.runs.run(run_id)["state"] == "open"


def test_adoption_rotates_the_key_and_the_old_binding_loses_authority(tmp_path):
    """The done-when's second half: the gone lead, still running somewhere, cannot act after an adoption."""
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    old_key, old_conversation = service.key_in(lead), fake.conversations[lead]
    fake.drop(lead)
    adopter = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    launch_key = service.key_in(adopter)
    ok(raw(service, "adopt", {"run": run_id}, adopter, launch_key, at(adopter)))

    for key in (old_key, launch_key):
        status, body = raw(service, "status", {}, None, key)
        assert status == 403 and "not current" in body["error"], body
    assert keys.read_key(service.keys.directory, old_conversation) is None, "its file is gone too"
    new_key = service.key_in(adopter)
    assert new_key not in (old_key, launch_key)
    assert ok(raw(service, "status", {}, None, new_key))["run"] == run_id
    assert service.keys.record(service.runs.run(run_id)["lead_identity"])["generation"] == 2


def orphan(service, fake):
    """A run whose lead is gone, and a freshly launched lead to adopt it."""
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    fake.drop(lead)
    adopter = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    return run_id, adopter


def test_a_failed_restamp_leaves_the_adopter_as_it_was(tmp_path):
    service, fake, _ = build(tmp_path)
    run_id, adopter = orphan(service, fake)
    restamp = service.bridge.restamp
    service.bridge.restamp = lambda *args: False
    status, body = service.handle("adopt", {"run": run_id}, adopter)
    assert status == 500 and "not adopted" in body["error"]
    assert ok(service.handle("whoami", {}, adopter))["run"] is None, "its own key again, on its own identity"
    service.bridge.restamp = restamp
    assert ok(service.handle("adopt", {"run": run_id}, adopter))["run"] == run_id
    assert ok(service.handle("status", {}, adopter))["run"] == run_id


def test_a_key_that_fails_to_write_never_touches_the_adopters_identity(tmp_path, monkeypatch):
    """The key is issued before the restamp, so a failed write leaves the pane as it was; no restamp back to
    fail."""
    service, fake, _ = build(tmp_path)
    run_id, adopter = orphan(service, fake)
    stamps = []
    service.bridge.restamp = lambda session, stamp: stamps.append(stamp) and False
    real_write = keys.write_key
    monkeypatch.setattr(keys, "write_key", lambda path, token: (_ for _ in ()).throw(keys.KeyWriteError("disk full")))
    status, body = service.handle("adopt", {"run": run_id}, adopter)
    assert status == 503 and "not adopted" in body["error"] and stamps == []
    monkeypatch.setattr(keys, "write_key", real_write)
    assert ok(service.handle("whoami", {}, adopter))["run"] is None, "its own key, on its own identity"


def test_an_adoption_cut_off_before_its_restamp_is_recovered_by_a_bind(tmp_path):
    """A crash between the issue and the restamp: the conversation holds the run's key, the pane still wears its
    own identity. The CLI is told `no_key`, its bind takes the conversation back, and the adopt can run again."""
    service, fake, _ = build(tmp_path)
    run_id, adopter = orphan(service, fake)
    conversation = fake.conversations[adopter]
    service.keys.issue(service.runs.run(run_id)["lead_identity"], conversation, keys.ADOPTED, take_over=True)
    status, body = raw(service, "status", {}, adopter, service.key_in(adopter), at(adopter))
    assert status == 403 and body["code"] == keys.NO_KEY, body

    service.note_heard(adopter, f"%{adopter}", conversation)
    fresh = ok(raw(service, "bind", {"conversation": conversation}, adopter, None, at(adopter)))["key"]
    assert ok(raw(service, "whoami", {}, adopter, fresh, at(adopter)))["run"] is None
    assert ok(service.handle("adopt", {"run": run_id}, adopter))["run"] == run_id
    assert ok(service.handle("status", {}, adopter))["run"] == run_id


def test_only_the_pane_an_adoption_was_cut_from_takes_its_conversation_back(tmp_path):
    service, fake, _ = build(tmp_path)
    run_id, adopter = orphan(service, fake)
    other, _ = launch_and_start(service, fake, steps=("S1",))
    conversation = fake.conversations[adopter]
    service.keys.issue(service.runs.run(run_id)["lead_identity"], conversation, keys.ADOPTED, take_over=True)
    service.note_heard(other, f"%{other}", conversation)
    status, _ = raw(service, "bind", {"conversation": conversation}, other, None, at(other))
    assert status == 409, "another lead's pane gets nothing from it"
    assert service.keys.identity_of_conversation(conversation) == service.runs.run(run_id)["lead_identity"]
    assert ok(service.handle("status", {}, other))["run"] != run_id, "nor does its own key change"


def test_a_finished_adoption_is_never_taken_back(tmp_path):
    service, fake, _ = build(tmp_path)
    run_id, adopter = orphan(service, fake)
    conversation = fake.conversations[adopter]
    ok(service.handle("adopt", {"run": run_id}, adopter))
    service.note_heard(adopter, f"%{adopter}", conversation)
    ok(raw(service, "bind", {"conversation": conversation}, adopter, None, at(adopter)))  # wears the run's identity
    assert ok(service.handle("status", {}, adopter))["run"] == run_id, "the bind rotated the RUN's key, as before"


def test_resume_rotates_the_runs_key_too(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    old_key = service.key_in(lead)
    fake.drop(lead)
    resumed = ok(service.handle("launch", {"profile": "a", "resume": run_id}, None))["session"]
    assert raw(service, "status", {}, None, old_key)[0] == 403, "the conversation the RESUME replaced"
    assert ok(raw(service, "status", {}, None, service.key_in(resumed)))["run"] == run_id


def test_a_failed_launch_leaves_no_live_key(tmp_path):
    service, fake, _ = build(tmp_path)
    service.bridge.spawn = lambda *args, **kwargs: (503, {"error": "no CLI"})
    status, _ = service.handle("launch", {"profile": "auto"}, None)
    assert status == 503
    with service.keys.db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM lead_keys WHERE revoked_at IS NULL").fetchone()[0] == 0
    assert not any(service.keys.directory.iterdir())


def test_a_key_survives_a_bridge_restart(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    key = service.key_in(lead)
    rebuilt, _, _ = build(tmp_path, clock)  # same rack.sqlite and key directory, no live rows at all
    assert ok(raw(rebuilt, "status", {}, None, key))["run"] == run_id


def test_two_runs_stay_apart(tmp_path):
    service, fake, _ = build(tmp_path)
    lead_a, run_a = launch_and_start(service, fake, steps=("S1",))
    lead_b, run_b = launch_and_start(service, fake, steps=("S1",))
    key_a, key_b = service.key_in(lead_a), service.key_in(lead_b)
    assert ok(raw(service, "whoami", {}, None, key_a))["run"] == run_a
    assert ok(raw(service, "whoami", {}, None, key_b))["run"] == run_b
    ok(raw(service, "cap", {"parallel": 1}, None, key_a))
    assert (service.runs.run(run_a)["parallel_max"], service.runs.run(run_b)["parallel_max"]) == (1, 3)
    status, body = raw(service, "cap", {"parallel": 2}, lead_b, key_a, at(lead_b))
    assert status == 403 and "another agent" in body["error"], "lead A's key from lead B's pane is a leaked key"


def test_a_worker_neither_holds_nor_borrows_a_lead_key(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    assert service.key_in(worker) is None
    status, body = raw(service, "status", {}, worker, service.key_in(lead), at(worker))
    assert status == 403 and "another agent" in body["error"]
    assert ok(service.handle("brief", {}, worker))["text"], "a worker's own verbs stay on its pane"
    service.note_heard(worker, f"%{worker}", fake.conversations[lead])
    assert raw(service, "bind", {"conversation": fake.conversations[lead]}, worker, None, at(worker))[0] == 403


def test_a_lead_key_never_reaches_a_worker_or_operator_verb(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, _ = launch_and_start(service, fake, steps=("S1",))
    key = service.key_in(lead)
    for verb, whose in (
        ("brief", "a worker's"),
        ("ready", "a worker's"),
        ("launch", "the operator's"),
        ("models", "the operator's"),
        ("rekey", "the operator's"),
        ("bind", "the pane's"),
    ):
        status, body = raw(service, verb, {"profile": "auto", "lead": lead}, None, key)
        assert status == 403 and whose in body["error"], (verb, body)
    status, body = raw(service, "merge-mode", {"lead": lead, "merge": "auto"}, None, key)
    assert status == 403 and service.runs.merge_mode(service.runs.runs()[0]["lead_identity"]) == "manual"
    assert raw(service, "rekey", {"lead": lead}, lead, None, at(lead))[0] == 403, "REKEY is never a pane's"


# ── the rebind: the pane comes from X-VC-Pane, the evidence from that pane's own relay ──────────────────────


def test_a_lead_launched_before_keys_gets_one_through_a_verified_rebind(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    conversation = fake.conversations[lead]
    legacy(service, fake, lead)
    assert raw(service, "status", {}, lead, None, at(lead))[0] == 403

    named = {"conversation": conversation}
    status, body = raw(service, "bind", named, lead, None, None)
    assert status == 403 and "own rack pane" in body["error"], "a body's session is no pane"
    status, body = raw(service, "bind", named, lead, None, at(lead))
    assert status == 403 and "never named" in body["error"], "nothing this pane's relay said"
    service.note_heard(lead, "%other", conversation)
    assert raw(service, "bind", named, lead, None, at(lead))[0] == 403, "another pane's relay proves nothing here"
    fake.row("vc-7", "77777777-7777-4777-8777-777777777777")
    service.note_heard("vc-7", "%vc-7", conversation)
    assert raw(service, "bind", named, "vc-7", None, at("vc-7"))[0] == 403, "not a lead"

    service.note_heard(lead, f"%{lead}", conversation)
    body = ok(raw(service, "bind", named, lead, None, at(lead)))
    assert body["conversation"] == conversation and service.keys.identity_for(body["key"]) is not None
    assert body["key"] not in body["text"]
    assert ok(raw(service, "status", {}, None, body["key"]))["run"] == run_id
    assert [e["kind"] for e in service.runs.history(run_id, 50)].count("rebound") == 1


def test_a_conversation_the_pane_never_reported_cannot_take_a_live_key(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, _ = launch_and_start(service, fake, steps=("S1",))
    key, other = service.key_in(lead), "1" * 8 + "-1111-4111-8111-" + "1" * 12
    status, _ = raw(service, "bind", {"conversation": other}, lead, None, at(lead))
    assert status == 403 and service.key_in(lead) == key and service.keys.identity_for(key) is not None


@pytest.mark.parametrize("how", ["operator's grant", "the pane's own relay"])
def test_a_bind_never_takes_another_leads_conversation(tmp_path, how):
    """Lead A's pane names lead B's conversation (under a REKEY grant any conversation passes the evidence
    check): refused, and B keeps its key, in tmux and out of it."""
    service, fake, _ = build(tmp_path)
    lead_a, run_a = launch_and_start(service, fake, steps=("S1",))
    lead_b, run_b = launch_and_start(service, fake, steps=("S1",))
    b_conversation, b_key = fake.conversations[lead_b], service.key_in(lead_b)
    if how == "operator's grant":
        rekey(service, lead_a)
    else:
        service.note_heard(lead_a, f"%{lead_a}", b_conversation)
    status, body = raw(service, "bind", {"conversation": b_conversation}, lead_a, None, at(lead_a))
    assert status == 409 and "another lead's live key" in body["error"] and "key" not in body, body

    assert keys.read_key(service.keys.directory, b_conversation) == b_key, "B's file still holds B's token"
    assert service.keys.identity_for(b_key) == service.runs.run(run_b)["lead_identity"]
    assert ok(raw(service, "status", {}, lead_b, b_key, at(lead_b)))["run"] == run_b, "B in tmux"
    assert ok(raw(service, "whoami", {}, None, b_key))["run"] == run_b, "B outside tmux, on its own run"
    assert ok(raw(service, "whoami", {}, None, service.key_in(lead_a)))["run"] == run_a, "A keeps its own"


def test_a_conversation_rotated_away_is_no_evidence_any_more(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, _ = launch_and_start(service, fake, steps=("S1",))
    first, second = fake.conversations[lead], "4" * 8 + "-4444-4444-8444-" + "4" * 12
    service.note_heard(lead, f"%{lead}", first)
    service.note_heard(lead, f"%{lead}", second)
    ok(raw(service, "bind", {"conversation": second}, lead, None, at(lead)))
    status, body = raw(service, "bind", {"conversation": first}, lead, None, at(lead))
    assert status == 403 and "never named" in body["error"], "the id it rotated away from proves nothing now"


def test_a_killed_panes_relay_is_no_evidence_for_the_next_one(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    conversation = fake.conversations[lead]
    legacy(service, fake, lead)
    service.note_heard(lead, f"%{lead}", conversation)
    fake.drop(lead)
    service.tick()
    fake.row(lead, service.runs.run(run_id)["lead_identity"])  # the name and identity back, the relay not
    status, body = raw(service, "bind", {"conversation": conversation}, lead, None, at(lead))
    assert status == 403 and "never named" in body["error"]


def test_the_operators_grant_runs_out(tmp_path):
    """An old CLI never binds, so the clock ends the pane-name authority REKEY gave it."""
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    legacy(service, fake, lead)
    rekey(service, lead)
    assert ok(raw(service, "status", {}, lead, None, at(lead)))["run"] == run_id
    clock.now += REKEY_GRANT_SECONDS
    status, body = raw(service, "status", {}, lead, None, at(lead))
    assert status == 403 and body["code"] == keys.NO_KEY
    assert service.merge_view(lead)["rekey"] is True, "the pane offers REKEY again"
    status, _ = raw(service, "bind", {}, lead, None, at(lead))
    assert status == 409, "nor does the spent grant bind"


def test_an_ended_lead_whose_pane_is_live_binds_a_new_key_and_starts_again(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    key, conversation = service.key_in(lead), fake.conversations[lead]
    ok(service.handle("abandon", {"step": "S1", "reason": "done otherwise"}, lead))
    ok(service.handle("end", {"report": "r"}, lead))
    assert raw(service, "status", {}, None, key)[0] == 403, "revoked at the end"
    assert keys.read_key(service.keys.directory, conversation) is None
    clock.now += 1
    service.note_heard(lead, f"%{lead}", conversation)
    fresh = ok(raw(service, "bind", {"conversation": conversation}, lead, None, at(lead)))["key"]
    started = ok(raw(service, "start", {"title": "Again", "plan_text": "# plan"}, lead, fresh, at(lead)))
    assert started["run"] != run_id and ok(raw(service, "whoami", {}, None, fresh))["run"] == started["run"]


def test_a_key_left_live_by_a_stopped_end_dies_on_its_next_use(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    key = service.key_in(lead)
    ok(service.handle("abandon", {"step": "S1", "reason": "r"}, lead))
    clock.now += 1
    service.runs.end(run_id, "r")  # `verb_end` stopped before its revoke
    assert raw(service, "status", {}, None, key)[0] == 403
    assert service.keys.record(service.runs.run(run_id)["lead_identity"])["revoked_at"] is not None


def test_a_reissue_keeps_the_file_another_lead_now_holds(tmp_path):
    service, _, _ = build(tmp_path)
    one, two = "1" * 8 + "-1111-4111-8111-" + "1" * 12, "2" * 8 + "-2222-4222-8222-" + "2" * 12
    _, a_token = service.keys.issue("A", one, "launch")
    with pytest.raises(keys.KeyHeldError):
        service.keys.issue("B", one, "rebind")  # only an adoption takes a conversation another key holds
    assert keys.read_key(service.keys.directory, one) == a_token and service.keys.record("B") is None
    _, b_token = service.keys.issue("B", one, "adopt", take_over=True)  # one conversation, one key: A's goes
    service.keys.issue("A", two, "rebind")
    assert keys.read_key(service.keys.directory, one) == b_token, "B's file stays"
    service.keys.revoke("A", "test")
    assert keys.read_key(service.keys.directory, one) == b_token


# ── the operator's REKEY: when the pane cannot prove its conversation ────────────────────────────────────────


def rekey(service, lead):
    return ok(raw(service, "rekey", {"lead": lead}, None, None, None))


def test_an_older_cli_acts_from_its_pane_once_the_operator_says_so(tmp_path):
    """(c) A CLI from before keys sends its pane and no key: refused, naming REKEY; the press lets that pane act."""
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    legacy(service, fake, lead)
    status, body = raw(service, "status", {}, lead, None, at(lead))
    assert status == 403 and "REKEY" in body["error"]
    assert service.merge_view(lead)["rekey"] is True, "the pane draws REKEY"
    assert raw(service, "status", {}, lead, None, None)[0] == 403, "the grant before it exists"
    rekey(service, lead)
    assert "rekey" not in service.merge_view(lead)
    assert ok(raw(service, "status", {}, lead, None, at(lead)))["run"] == run_id
    assert raw(service, "status", {"binds": True}, lead, None, at(lead))[1]["code"] == keys.NO_KEY, "a new CLI binds"
    assert raw(service, "status", {}, lead, None, None)[0] == 403, "a body's session is never the granted pane"
    fake.row(lead, "99999999-9999-4999-8999-999999999999")  # the name came back on another agent
    assert raw(service, "status", {}, lead, None, at(lead))[0] == 403


def test_rekey_needs_a_live_lead(tmp_path):
    service, fake, _ = build(tmp_path)
    fake.row("vc-3", "33333333-3333-4333-8333-333333333333")
    assert raw(service, "rekey", {"lead": "vc-3"}, None, None, None)[0] == 409
    assert raw(service, "rekey", {"lead": "nobody"}, None, None, None)[0] == 409


# ── a parked lead: Claude moved the conversation to its background host, a new id and no pane ───────────────


def test_a_parked_lead_binds_with_no_pane_from_the_park_claude_recorded(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    launch_key, parked = service.key_in(lead), fake.park(lead)

    status, body = raw(service, "status", {"binds": True}, None, None, None)
    assert status == 403 and body["code"] == keys.NO_KEY and "background host" in body["error"], body
    body = ok(raw(service, "bind", {"conversation": parked.upper()}, None, None, None))
    assert service.keys.record(service.runs.run(run_id)["lead_identity"])["conversation"] == parked
    assert body["key"] not in body["text"] and "in tmux or not" in body["text"]
    assert ok(raw(service, "status", {}, None, body["key"]))["run"] == run_id
    assert service.keys.identity_for(launch_key) is None, "the pane's earlier conversation lost the key"
    rebound = [e for e in service.runs.history(run_id, 50) if e["kind"] == "rebound"]
    assert [e["detail"]["by"] for e in rebound] == ["park"]


def test_a_bind_with_no_pane_needs_a_park_of_a_live_leads_pane(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    key, stranger = service.key_in(lead), "8" * 8 + "-8888-4888-8888-" + "8" * 12

    for payload in ({}, {"conversation": stranger}, {"session": lead, "conversation": fake.conversations[lead]}):
        status, body = raw(service, "bind", payload, payload.get("session"), None, None)
        assert status == 403 and "own rack pane" in body["error"], (payload, body)

    fake.row("vc-7", "77777777-7777-4777-8777-777777777777")
    status, body = raw(service, "bind", {"conversation": fake.park("vc-7")}, None, None, None)
    assert status == 403 and "not launched as a LEAD" in body["error"], "a park of any other pane binds nothing"

    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    assert raw(service, "bind", {"conversation": fake.park(worker)}, None, None, None)[0] == 403, "nor a worker's"

    parked = fake.park(lead)
    fake.drop(lead)
    status, body = raw(service, "bind", {"conversation": parked}, None, None, None)
    assert status == 403 and "not a live rack session" in body["error"], "the pane that parked it is gone"
    assert service.keys.identity_for(key) is not None, "and no refusal touched the live key"


def test_a_park_never_takes_another_leads_conversation(tmp_path):
    service, fake, _ = build(tmp_path)
    lead_a, _ = launch_and_start(service, fake, steps=("S1",))
    lead_b = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    b_key = service.key_in(lead_b)
    fake.parked[fake.conversations[lead_b]] = (lead_a, f"%{lead_a}")  # an index that ties B's conversation to A
    status, body = raw(service, "bind", {"conversation": fake.conversations[lead_b]}, None, None, None)
    assert status == 409 and "another lead" in body["error"], body
    assert service.keys.identity_for(b_key) is not None


def test_a_parked_lead_keeps_its_guards_before_it_binds(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    parked = fake.park(lead)
    denied = service.hook_tool_keyed({"session_id": parked, "tool_name": "Edit"})
    assert denied["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert service.hook_tool_keyed({"session_id": parked, "tool_name": "Bash"}) is None
    assert run_id in service.hook_prompt_keyed({"session_id": parked})
    fake.row("vc-7", "77777777-7777-4777-8777-777777777777")
    other = fake.park("vc-7")
    assert service.hook_tool_keyed({"session_id": other, "tool_name": "Edit"}) is None, "a park of no lead's pane"
    assert service.hook_prompt_keyed({"session_id": other}) is None


# ── the CLI: `tldrack lead` finds or binds the key by itself, in tmux or not ───────────────────────────────


class Wire:
    """`mission_cli.call` replaced by the service, as main.py hands it a request: the body's session, the key
    header, and (when the CLI runs in a pane) the pane main.py would resolve from X-VC-Pane."""

    def __init__(self, service) -> None:
        self.service = service
        self.calls: list[tuple[str, dict, dict]] = []

    def __call__(self, path, body=None, *, headers=None, **_kwargs):
        body, headers = dict(body or {}), dict(headers or {})
        self.calls.append((path, body, headers))
        if path == "/lead/state":
            return self.service.state_view()
        if path == "/plan/mine":
            return {"ok": True, "path": None}
        session = lead_cli.own_session()
        verb = path.rsplit("/", 1)[1]
        status, answer = raw(
            self.service, verb, body, body.get("session"), headers.get(keys.KEY_HEADER), at(session) if session else None
        )
        if status >= 400:
            raise BridgeRefused(answer["error"], status, answer)
        return answer

    def paths(self):
        return [path for path, _, _ in self.calls]


@pytest.fixture
def cli(tmp_path, monkeypatch):
    service, fake, _ = build(tmp_path)
    shell = {"dir": service.keys.directory, "lineage": None}
    monkeypatch.setattr(keys, "key_dir", lambda: shell["dir"])
    monkeypatch.setattr(lead_cli, "key_dir", lambda: shell["dir"])
    monkeypatch.setattr(lead_cli, "own_lineage", lambda: shell["lineage"])
    wire = Wire(service)
    monkeypatch.setattr(lead_cli, "bridge_call", wire)
    for name in ("TMUX", "TMUX_PANE", keys.CONVERSATION_ENV, keys.CODEX_CONVERSATION_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(lead_cli, "own_session", lambda: None)
    return service, fake, wire, shell


def in_pane(monkeypatch, session):
    monkeypatch.setattr(lead_cli, "own_session", lambda: session)
    monkeypatch.setattr(lead_cli, "require_session", lambda: session)


def run_cli(*args):
    return CliRunner().invoke(lead_cli.lead, list(args), catch_exceptions=False)


def test_the_cli_reads_status_with_both_tmux_variables_unset(cli, monkeypatch):
    service, fake, wire, _ = cli
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    fake.drop(lead)
    monkeypatch.setenv(keys.CONVERSATION_ENV, fake.conversations[lead])
    result = run_cli("status")
    assert result.exit_code == 0 and run_id in result.output, result.output
    path, body, headers = wire.calls[0]
    assert path == "/lead/status" and "session" not in body and keys.KEY_HEADER in headers
    assert "/lead/bind" not in wire.paths(), "no pane: nothing to bind from"
    assert run_cli("whoami").output.startswith(run_id)


def test_codex_lead_binds_only_its_pane_reported_thread_and_rotates_on_resume(cli, monkeypatch):
    service, fake, wire, _ = cli
    service.bridge.ranked = lambda: ["codex", "a"]
    lead = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    assert fake.spawned[0]["profile"] == "codex" and lead not in fake.conversations
    assert service.hook_tool(lead, {"tool_name": "apply_patch"})["hookSpecificOutput"]["permissionDecision"] == "deny"
    thread = keys.new_conversation()
    in_pane(monkeypatch, lead)
    monkeypatch.setenv(keys.CODEX_CONVERSATION_ENV, thread)
    assert run_cli("status").exit_code != 0
    service.note_heard(lead, f"%{lead}", thread)
    assert run_cli("status", "--json").exit_code == 0
    assert wire.paths()[-3:] == ["/lead/status", "/lead/bind", "/lead/status"]
    key = keys.own_key()
    assert key
    run = ok(raw(service, "start", {"title": "Test", "plan_text": "# plan"}, lead, key, at(lead)))["run"]
    fake.drop(lead)
    resumed = ok(service.handle("launch", {"profile": "codex", "resume": run}, None))["session"]
    assert raw(service, "status", {}, None, key)[0] == 403 and keys.own_key() is None
    in_pane(monkeypatch, resumed)
    fresh = keys.new_conversation()
    service.note_heard(resumed, f"%{resumed}", fresh)
    monkeypatch.setenv(keys.CODEX_CONVERSATION_ENV, fresh)
    assert run in run_cli("status").output
    assert keys.own_key() and keys.own_key() != key


def test_the_cli_binds_a_legacy_lead_by_itself_from_its_pane(cli, monkeypatch):
    service, fake, wire, _ = cli
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    conversation = fake.conversations[lead]
    legacy(service, fake, lead)
    in_pane(monkeypatch, lead)
    monkeypatch.setenv(keys.CONVERSATION_ENV, conversation)
    service.note_heard(lead, f"%{lead}", conversation)  # the PreToolUse of the Bash call that runs the CLI
    result = run_cli("status")
    assert result.exit_code == 0 and run_id in result.output, result.output
    assert wire.paths()[:3] == ["/lead/status", "/lead/bind", "/lead/status"]
    assert keys.KEY_HEADER in wire.calls[2][2]
    run_cli("status")
    assert wire.paths().count("/lead/bind") == 1, "the key is on disk now"


def test_the_cli_binds_a_parked_lead_by_itself_with_no_pane(cli, monkeypatch):
    """Claude's background host: no `$TMUX_PANE`, and a conversation id no key file is named by."""
    service, fake, wire, shell = cli
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    parked = fake.park(lead)
    monkeypatch.setenv(keys.CONVERSATION_ENV, parked)
    result = run_cli("status")
    assert result.exit_code == 0 and run_id in result.output, result.output
    assert wire.paths()[:3] == ["/lead/status", "/lead/bind", "/lead/status"]
    assert wire.calls[1][1] == {"conversation": parked}, "it names its conversation and no session"
    assert keys.read_key(shell["dir"], parked) is not None
    run_cli("status")
    assert wire.paths().count("/lead/bind") == 1, "the key is on disk now"


def test_a_shell_with_no_pane_and_no_park_is_told_what_a_bind_needs(cli, monkeypatch):
    service, fake, wire, _ = cli
    lead, _ = launch_and_start(service, fake, steps=("S1",))
    result = CliRunner().invoke(lead_cli.lead, ["status"])
    assert result.exit_code == 1 and "/lead/bind" not in wire.paths(), "no pane, no conversation: nothing to send"
    monkeypatch.setenv(keys.CONVERSATION_ENV, "8" * 8 + "-8888-4888-8888-" + "8" * 12)
    result = CliRunner().invoke(lead_cli.lead, ["status"])
    assert result.exit_code == 1 and wire.paths().count("/lead/bind") == 1
    assert "background host" in result.output and "REKEY" in result.output, "the verb's own answer, not the bind's"
    result = CliRunner().invoke(lead_cli.lead, ["bind"])
    assert result.exit_code == 1 and "session index" in result.output, "`lead bind` says why"
    monkeypatch.delenv(keys.CONVERSATION_ENV)
    result = CliRunner().invoke(lead_cli.lead, ["bind"])
    assert result.exit_code == 1 and "nothing to bind with" in result.output


def test_a_shell_with_no_conversation_id_binds_after_rekey(cli, monkeypatch):
    """(a) Claude names no conversation in the shell: the bind is refused until the operator presses REKEY; the
    key then lives in the pane's lineage slot."""
    service, fake, wire, shell = cli
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    legacy(service, fake, lead)
    in_pane(monkeypatch, lead)
    shell["lineage"] = service.runs.run(run_id)["lead_identity"]
    result = CliRunner().invoke(lead_cli.lead, ["status"])
    assert result.exit_code == 1 and "REKEY" in result.output
    rekey(service, lead)
    assert run_cli("status").exit_code == 0
    assert keys.read_slot(shell["dir"], shell["lineage"]) is not None
    run_cli("status")
    assert wire.paths().count("/lead/bind") == 2, "one refused, one granted, then the slot answers"


def test_a_shell_whose_conversation_the_hooks_never_named_binds_after_rekey(cli, monkeypatch):
    """(b) The shell's conversation id and the one the hooks reported differ."""
    service, fake, wire, _ = cli
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    legacy(service, fake, lead)
    in_pane(monkeypatch, lead)
    service.note_heard(lead, f"%{lead}", fake.conversations[lead])
    other = "5" * 8 + "-5555-4555-8555-" + "5" * 12
    monkeypatch.setenv(keys.CONVERSATION_ENV, other)
    result = CliRunner().invoke(lead_cli.lead, ["status"])
    assert result.exit_code == 1 and "REKEY" in result.output
    rekey(service, lead)
    assert run_cli("status").exit_code == 0 and keys.read_key(service.keys.directory, other) is not None


def test_a_shell_whose_state_directory_differs_keeps_the_key_it_was_given(cli, monkeypatch, tmp_path):
    """(d) The bridge writes its launch file where the shell never looks: the bind's answer lands in the shell's
    own directory, once, and every later call reads it there."""
    service, fake, wire, shell = cli
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    shell["dir"] = tmp_path / "the-shells-own-state" / "lead-keys"
    in_pane(monkeypatch, lead)
    conversation = fake.conversations[lead]
    monkeypatch.setenv(keys.CONVERSATION_ENV, conversation)
    service.note_heard(lead, f"%{lead}", conversation)
    assert run_cli("status").exit_code == 0 and run_cli("status").exit_code == 0
    assert wire.paths().count("/lead/bind") == 1 and keys.read_key(shell["dir"], conversation) is not None
    assert stat.S_IMODE(keys.key_file(shell["dir"], conversation).stat().st_mode) == 0o600


OLD_WHOAMI = {
    "no LEAD routes": MissingRoute("this bridge has no LEAD routes yet"),
    # A bridge with `/lead/<verb>` but no `whoami`: a 404 that says `ok`, which mission_cli.py reads as a refusal.
    "no whoami verb": BridgeRefused("no lead verb 'whoami'", 404, {"ok": False, "error": "no lead verb 'whoami'"}),
}


@pytest.mark.parametrize("bridge_age", OLD_WHOAMI)
def test_a_new_cli_on_an_old_bridge_works_as_before(monkeypatch, bridge_age):
    """(5) The CLI changes on pull, the bridge on restart: no bind round trip, and `own_run` by the pane."""
    calls = []

    def old_bridge(path, body=None, **_kwargs):
        calls.append(path)
        if path == "/lead/whoami":
            raise OLD_WHOAMI[bridge_age]
        if path == "/lead/state":
            return {"runs": [{"id": "R1", "lead_session": "lead-one", "steps": []}]}
        return {"ok": True, "text": "status"}

    monkeypatch.setattr(lead_cli, "bridge_call", old_bridge)
    in_pane(monkeypatch, "lead-one")
    monkeypatch.setattr(lead_cli, "own_lineage", lambda: None)
    assert lead_cli.own_run()["id"] == "R1"
    lead_cli.post("status")
    assert "/lead/bind" not in calls


def test_a_refused_whoami_is_never_taken_for_an_old_bridge(monkeypatch):
    refusal = BridgeRefused("needs the lead's key", 403, {"ok": False, "error": "needs the lead's key", "code": "x"})

    def bridge(path, body=None, **_kwargs):
        raise refusal if path == "/lead/whoami" else AssertionError(f"no fallback: {path}")

    monkeypatch.setattr(lead_cli, "bridge_call", bridge)
    in_pane(monkeypatch, "lead-one")
    monkeypatch.setattr(lead_cli, "own_lineage", lambda: None)
    with pytest.raises(BridgeRefused):
        lead_cli.own_run()


def test_a_key_is_never_printed_typed_or_logged(cli, monkeypatch, capsys):
    service, fake, wire, _ = cli
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    first = service.key_in(lead)
    seen = {first}
    monkeypatch.setenv(keys.CONVERSATION_ENV, fake.conversations[lead])
    outputs = [run_cli("status").output, run_cli("whoami", "--json").output]
    in_pane(monkeypatch, lead)
    service.note_heard(lead, f"%{lead}", fake.conversations[lead])
    outputs.append(run_cli("bind").output)
    seen.add(service.key_in(lead))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker_appears(service, fake, lead, "S1", run_id)
    service.tick()
    fake.drop(lead)
    adopter = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    seen.add(service.key_in(adopter))
    ok(service.handle("adopt", {"run": run_id}, adopter))
    seen.add(service.key_in(adopter))
    outputs.append(ok(service.handle("status", {}, adopter))["text"])
    outputs.append(raw(service, "status", {}, None, first)[1]["error"])
    with service.keys.db.read() as conn:
        events = json.dumps([dict(r) for r in conn.execute("SELECT * FROM lead_events")])
    captured = capsys.readouterr()
    haystack = "\n".join(
        [
            *outputs,
            *(s["prompt"] or "" for s in fake.spawned),
            *(text for _, text in fake.typed),
            json.dumps(service.state_view()),
            json.dumps(service.merge_view(adopter)),
            json.dumps(wire.calls[0][1]),
            events,
            captured.out,
            captured.err,
        ]
    )
    assert len(seen) == 4 and None not in seen
    assert not [key for key in seen if key in haystack]


# ── guards follow the key: a lead outside tmux still may not edit ───────────────────────────────────────────


def test_a_pane_less_hook_gets_the_leads_guards_by_its_keys_conversation(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    conversation = fake.conversations[lead]
    fake.drop(lead)
    denied = service.hook_tool_keyed({"session_id": conversation, "tool_name": "Edit"})
    assert denied["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert service.hook_tool_keyed({"session_id": conversation, "tool_name": "Bash"}) is None
    assert run_id in service.hook_prompt_keyed({"session_id": conversation})
    stranger = "6" * 8 + "-6666-4666-8666-" + "6" * 12
    assert service.hook_tool_keyed({"session_id": stranger, "tool_name": "Edit"}) is None
    assert service.hook_prompt_keyed({"session_id": stranger}) is None
    ok(service.handle("abandon", {"step": "S1", "reason": "r"}, None, key=service.key_in(lead), pane=None))
    ok(service.handle("end", {}, None, key=service.key_in(lead), pane=None))
    assert service.hook_tool_keyed({"session_id": conversation, "tool_name": "Edit"}) is None, "a revoked key guards nothing"


# ── over real HTTP: main.py's /hook and /lead/* decide the pane and the evidence, not the fakes ─────────────


SECRET = "s" * 43
BROWSER = {"Origin": "http://localhost:5173", "Sec-Fetch-Site": "cross-site"}


@pytest.fixture
def bridge(tmp_path):
    """The real handler, with its LEAD service pointed at the fake rack (no tmux): the routes, the pane
    resolution and the hook path are main.py's own."""
    (tmp_path / ".claude-a").mkdir()
    registry = ProfileRegistry(
        [Profile("a", "A", "claude", str(tmp_path / ".claude-a"), True)],
        "a",
        home=tmp_path,
        source="file",
        which=lambda name: f"/usr/bin/{name}",
    )
    panes: dict[str, str] = {}
    handler = build_status_handler(
        store=StatusStore(),
        icon_store=SessionIconStore(tmp_path / "icons.json"),
        model_store=SessionModelStore(tmp_path / "models.json"),
        default_session="tldrack",
        bridge_info={"pid": 1, "started_at": 0},
        control=ShutdownControl("status-only"),
        rack_db=RackDb(tmp_path / "rack.sqlite"),
        decision_secret=DecisionSecret(SECRET),
        profiles=registry,
        pane_sessions=PaneSessionCache(read=lambda: dict(panes)),
        settings=DEV_SETTINGS,
    )
    fake = FakeBridge(tmp_path)
    service = handler.lead
    service.bridge, service.gate = fake.bridge(), OpenGate()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], service, fake, panes
    httpd.shutdown()
    httpd.server_close()


def call(port, method, path, body=None, headers=None):
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request(
        method,
        path,
        body=json.dumps(body) if body is not None else None,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    response = conn.getresponse()
    payload = json.loads(response.read() or b"{}")
    conn.close()
    return response.status, payload


def test_a_forged_hook_record_and_a_named_session_never_bind_a_lead_key(bridge):
    port, service, fake, panes = bridge
    lead = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    real, forged = fake.conversations[lead], "7" * 8 + "-7777-4777-8777-" + "7" * 12
    fake.row("vc-9", "99999999-9999-4999-8999-999999999999")
    panes.update({"%1": lead, "%2": "vc-9"})
    key = keys.read_key(service.keys.directory, real)

    # The review's attack: a `?session=` hook writes the record, then a bind names the lead's session.
    hook = {"session_id": forged, "tool_name": "Bash", "tool_input": {"command": "true"}}
    assert call(port, "POST", f"/hook?session={lead}&event=PreToolUse", hook)[0] == 200
    status, body = call(port, "POST", "/lead/bind", {"session": lead, "conversation": forged})
    assert status == 403 and "own rack pane" in body["error"]
    status, _ = call(port, "POST", "/lead/bind", {"session": lead, "conversation": forged}, {"X-VC-Pane": "%1"})
    assert status == 403, "a ?session= hook is no evidence, even with the right pane"
    assert call(port, "POST", "/hook?event=PreToolUse", hook, {"X-VC-Pane": "%2"})[0] == 200
    status, _ = call(port, "POST", "/lead/bind", {"conversation": forged}, {"X-VC-Pane": "%1"})
    assert status == 403, "another pane's relay is no evidence for this one"
    assert keys.read_key(service.keys.directory, real) == key and service.keys.identity_for(key) is not None
    assert keys.read_key(service.keys.directory, forged) is None

    status, body = call(port, "POST", "/lead/status", {"session": lead})
    assert status == 403 and body["code"] == keys.NO_KEY, "a named session is no lead's authority"
    assert call(port, "POST", "/lead/status", {}, {keys.KEY_HEADER: key})[0] == 200

    # The pane's own relay names its conversation; then its bind is good, and the key comes back once.
    assert call(port, "POST", "/hook?event=PreToolUse", {**hook, "session_id": real}, {"X-VC-Pane": "%1"})[0] == 200
    status, body = call(port, "POST", "/lead/bind", {"conversation": real}, {"X-VC-Pane": "%1"})
    assert status == 200 and call(port, "POST", "/lead/status", {}, {keys.KEY_HEADER: body["key"]})[0] == 200
    assert service.keys.identity_for(key) is None, "rotated"


def test_a_lead_outside_tmux_keeps_its_guards_and_gains_nothing(bridge):
    port, service, fake, panes = bridge
    lead = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    conversation = fake.conversations[lead]
    edit = {
        "session_id": conversation,
        "tool_name": "Edit",
        "tool_input": {"file_path": "/x", "old_string": "a", "new_string": "b"},
    }
    status, body = call(port, "POST", "/hook?event=PreToolUse", edit, {"X-VC-Pane": ""})
    assert status == 200 and body["hookSpecificOutput"]["permissionDecision"] == "deny"
    status, body = call(
        port, "POST", "/hook?event=UserPromptSubmit", {"session_id": conversation, "prompt": "go"}, {"X-VC-Pane": ""}
    )
    assert "additionalContext" in body["hookSpecificOutput"]
    stranger = {**edit, "session_id": "8" * 8 + "-8888-4888-8888-" + "8" * 12}
    assert call(port, "POST", "/hook?event=PreToolUse", stranger, {"X-VC-Pane": ""})[1] == {
        "ok": True,
        "ignored": "no tmux session",
    }
    panes["%1"] = lead
    keys.key_file(service.keys.directory, conversation).unlink()
    status, _ = call(port, "POST", "/lead/bind", {"conversation": conversation}, {"X-VC-Pane": "%1"})
    assert status == 403, "a pane-less hook is no evidence for a bind"


def test_rekey_is_the_operators_behind_the_decision_secret(bridge):
    port, service, fake, panes = bridge
    lead = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    panes["%1"] = lead
    assert call(port, "POST", "/lead/rekey", {"lead": lead})[0] == 403, "no secret"
    assert call(port, "POST", "/lead/rekey", {"lead": lead}, {"X-VC-Pane": "%1", "X-VC-Decision-Secret": SECRET})[0] == 403
    status, body = call(port, "POST", "/lead/rekey", {"lead": lead}, {**BROWSER, "X-VC-Decision-Secret": SECRET})
    assert status == 200 and lead in body["text"]
    status, body = call(port, "POST", "/lead/bind", {}, {"X-VC-Pane": "%1"})
    assert status == 200 and body["slot"] and service.keys.identity_for(body["key"]) is not None


# ── a held run (lead/runs.py § A HELD RUN; LEAD plan "Keep a LEAD run moving overnight", step 3.3) ──────────────


def lead_wakes(fake, lead):
    return [line for session, line in fake.typed if session == lead and line.startswith("<rack-wake")]


def test_a_hold_mid_step_keeps_the_worker_and_its_news_and_resumes_exactly_once(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1", "S2", "S3"), parallel=1)
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    ok(service.handle("status", {}, lead))
    fake.typed.clear()

    held = ok(service.handle("hold", {"reason": "operator: stop after S1 for a review"}, lead))
    assert held["hold"]["reason"] == "operator: stop after S1 for a review" and held["in_flight"] == ["S1"]
    assert "S1 keep working" in held["text"]
    status, body = service.handle("hold", {"reason": "again"}, lead)
    assert status == 409 and "stop after S1" in body["error"], "the first hold stands, with its own words"
    assert service.handle("hold", {"reason": "  "}, lead)[0] == 400, "a hold says why"

    # The worker in flight keeps working: it asks, it reports ready, and the watcher records all of it.
    qid = ok(service.handle("ask", {"text": "which table?", "blocking": True}, worker))["question"]
    publish(fake, service.runs.step(run_id, "S1")["branch"])
    for _ in range(12):
        clock.now += 300
        service.tick()
    assert service.runs.step(run_id, "S1")["state"] == "published"
    assert [q["id"] for q in service.runs.questions(run_id)] == [qid], "its question is retained"
    assert lead_wakes(fake, lead) == [], "no wake while held"
    assert fake.pages == [] and service.state_view()["runs"][0]["stalled"] is None, "and no COORDINATOR STALLED"
    assert service.row_fields({"session": lead})["lead"]["stalled"] is None
    assert (
        service.state_view()["runs"][0]["wake"]["reason"] == "the run is held: its wakes wait until the operator lifts the hold"
    )
    # The operator sees it: HELD on the lead's row, and what waits behind it.
    drawn = service.row_fields({"session": lead})["lead"]["hold"]
    assert drawn["reason"] == "operator: stop after S1 for a review" and drawn["by"] == lead
    assert drawn["waiting"] == {"events": drawn["waiting"]["events"], "questions": 1, "blocking": 1, "decisions": 0}
    assert drawn["waiting"]["events"] >= 2, "the question and the ready wait unheard"
    assert service.state_view()["runs"][0]["hold"] == drawn
    assert service.state_view()["runs"][0]["hold"]["reason"].startswith("operator:")

    # NEXT is the hold, alone: no answer, close, spawn, merge or end; and the store refuses the three that advance.
    view = ok(service.handle("status", {}, lead))
    assert [a["verb"] for a in view["next"]] == ["held"]
    assert "HELD: the run is held since" in view["text"] and "1 worker question waits above" in view["text"]
    assert "hold: held since" in view["text"] and qid in view["text"], "the question is shown, under the hold"
    assert "S1 ready" in view["text"], "what happened while held is in status"
    assert view["text"].count("wait for the operator's own prompt") >= 2, "NEXT and the hold line both say it"
    assert "lead resume" not in view["text"] and "lead resume" not in service.hook_prompt(lead), "and name no command"
    status, body = service.handle("spawn", {"step": "S2"}, lead)
    assert status == 409 and "held since" in body["error"] and "wait for the operator's own prompt" in body["error"]
    assert "lead resume" not in body["error"], "a refusal names no command that lifts the hold"
    assert service.handle("end", {}, lead)[0] == 409
    status, body = service.handle("merge", {"step": "S1"}, lead)
    assert status == 409 and body["code"] == "held"
    with pytest.raises(LeadError, match="held since"):  # the claim checks it again in its own transaction
        service.runs.note_spawn(run_id, "S2", expect=("pending",), branch="b", session="s", profile="a", follow_up=False)
    prompt = service.hook_prompt(lead)
    assert "HELD: this run is held since" in prompt and "Scope:" in prompt, "every prompt restates it"

    # A worker reports while the lead reads: still no wake. Then the operator lifts it, exactly once.
    fake.worktree.worker(service.runs.step(run_id, "S1")["branch"]).update(ci="failing")
    service.tick()
    resumed = ok(service.handle("resume", {"operator_said": "operator: review done, go on"}, lead))
    assert "resumed" in resumed["text"] and resumed["lifted"]["reason"].startswith("operator: stop")
    status, body = service.handle("resume", {"operator_said": "again"}, lead)
    assert status == 409 and "not held" in body["error"]
    history = service.runs.history(run_id, 200)
    assert [e["kind"] for e in history].count("hold_lifted") == 1 and [e["kind"] for e in history].count("hold") == 1
    (lifted,) = [e for e in history if e["kind"] == "hold_lifted"]
    assert lifted["detail"]["operator_said"] == "operator: review done, go on", "the operator's words are on the record"
    assert service.row_fields({"session": lead})["lead"]["hold"] is None, "HELD leaves the rack at the resume"

    # The resume rearms: one wake carries what waited out the hold, and NEXT is the lead's again.
    service.tick()
    (wake,) = lead_wakes(fake, lead)
    assert "the hold was lifted" in wake and "S1 CI failing" in wake
    service.tick()
    assert len(lead_wakes(fake, lead)) == 1, "exactly one"
    verbs = {(a["verb"], a.get("question") or a["step"]) for a in ok(service.handle("status", {}, lead))["next"]}
    assert ("answer", qid) in verbs and ("tell", "S1") in verbs and ("held", None) not in verbs


def test_a_hold_after_every_step_closed_survives_a_restart_and_an_adoption(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker_appears(service, fake, lead, "S1", run_id)
    branch = service.runs.step(run_id, "S1")["branch"]
    publish(fake, branch)
    fake.worktree.worker(branch).update(pr_state="merged")  # the operator merged it
    service.tick()
    ok(service.handle("close", {"step": "S1"}, lead))
    assert [a["verb"] for a in ok(service.handle("status", {}, lead))["next"]] == ["end"]
    ok(service.handle("hold", {"reason": "operator: hold before phase 2"}, lead))
    fake.typed.clear()
    assert [a["verb"] for a in ok(service.handle("status", {}, lead))["next"]] == ["held"], "ahead of end"
    status, body = service.handle("end", {}, lead)
    assert status == 409 and "hold before phase 2" in body["error"]

    # The bridge restarts (same rack.sqlite) and the lead's host dies: the hold is in the store, not a conversation.
    rebuilt, _, _ = build(tmp_path, clock)
    rebuilt.bridge, rebuilt.fake = service.bridge, fake
    fake.drop(lead)
    rebuilt.tick()
    adopter = ok(rebuilt.handle("launch", {"profile": "auto"}, None))["session"]
    adopted = ok(rebuilt.handle("adopt", {"run": run_id}, adopter))
    assert adopted["hold"]["reason"] == "operator: hold before phase 2"
    assert "HELD: this run is held since" in adopted["text"], "an adoption changes who leads, never the hold"
    view = ok(rebuilt.handle("status", {}, adopter))
    assert [a["verb"] for a in view["next"]] == ["held"] and view["hold"]["reason"].startswith("operator:")
    assert rebuilt.handle("end", {}, adopter)[0] == 409
    for _ in range(12):
        clock.now += 300
        rebuilt.tick()
    assert fake.pages == [] and lead_wakes(fake, adopter) == []

    # RESUME (a new lead for the run) is not `lead resume`: the new lead's first line says the run is held.
    fake.drop(adopter)
    rebuilt.tick()
    relaunched = ok(rebuilt.handle("launch", {"profile": "a", "resume": run_id}, None))["session"]
    assert "HELD: this run is held since" in fake.spawned[-1]["prompt"]
    assert rebuilt.runs.run(run_id)["hold"] is not None

    # One resumption, within the scope the run had: NEXT is `end` again, and the run ends.
    scope = rebuilt.runs.run(run_id)["scope"]
    ok(rebuilt.handle("resume", {"operator_said": "operator: go on"}, relaunched))
    assert rebuilt.runs.run(run_id)["scope"] == scope
    assert [a["verb"] for a in ok(rebuilt.handle("status", {}, relaunched))["next"]] == ["end"]
    ok(rebuilt.handle("end", {"report": "done"}, relaunched))


def test_a_hold_closes_an_open_stall_and_the_resume_starts_the_clock_afresh(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker_appears(service, fake, lead, "S1", run_id)
    ok(service.handle("status", {}, lead))
    fake.typed.clear()
    fake.panes[lead] = "────────────────\n❯ half a sentence\n────────────────\n"  # the operator's draft holds every wake
    publish(fake, service.runs.step(run_id, "S1")["branch"])
    for _ in range(7):
        clock.now += 60
        service.tick()
    assert service.row_fields({"session": lead})["lead"]["stalled"] is not None and len(fake.pages) == 1
    assert service.typist.pending(), "an untyped wake line waits"

    ok(service.handle("hold", {"reason": "operator: going to bed"}, lead))
    assert service.row_fields({"session": lead})["lead"]["stalled"] is None, "closed at the hold, not a tick later"
    assert not [i for i in service.typist.pending() if i["kind"] == "wake"], "the untyped wake is taken back"
    assert service.runs.unwoken(run_id), "its events wait, unwoken"
    for _ in range(60):
        clock.now += 60
        service.tick()
    assert len(fake.pages) == 1 and lead_wakes(fake, lead) == []

    ok(service.handle("resume", {"operator_said": "operator: morning"}, lead))
    for _ in range(4):  # under the threshold, counted from the resume: events an hour old do not page at once
        clock.now += 60
        service.tick()
    assert len(fake.pages) == 1 and service.row_fields({"session": lead})["lead"]["stalled"] is None
    for _ in range(3):
        clock.now += 60
        service.tick()
    assert len(fake.pages) == 2, "a fresh episode, counted from the resume"
    fake.panes[lead] = CLAUDE_BOX
    service.tick()
    (wake,) = lead_wakes(fake, lead)
    assert "S1 ready" in wake and "the hold was lifted" in wake


def test_a_hold_that_lands_while_a_merge_reads_the_pr_stops_the_merge_before_it_is_sent(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("merge-mode", {"lead": lead, "merge": "auto"}, None))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker_appears(service, fake, lead, "S1", run_id)
    branch = service.runs.step(run_id, "S1")["branch"]
    publish(fake, branch)
    fake.gh.open_pr(branch)
    service.tick()
    gh = fake.gh

    def hold_while_reading(argv):
        if argv[1:3] == ["pr", "view"] and service.runs.run(run_id)["hold"] is None:
            service.runs.hold(run_id, by=lead, reason="operator: not yet")
        return gh(argv)

    service.bridge.gh = hold_while_reading
    status, body = service.handle("merge", {"step": "S1"}, lead)
    assert status == 409 and body["code"] == "held" and "not yet" in body["error"], body
    assert gh.merges() == [], "never sent"


def test_a_hold_that_lands_while_a_merge_waits_to_retry_stops_the_next_try(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("merge-mode", {"lead": lead, "merge": "auto"}, None))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker_appears(service, fake, lead, "S1", run_id)
    branch = service.runs.step(run_id, "S1")["branch"]
    publish(fake, branch)
    fake.gh.open_pr(branch)
    service.tick()
    fake.gh.refuse_merge = "Base branch was modified. Review and try the merge again."  # GitHub's passing trouble

    def sleep_then_hold(seconds):
        fake.gh.refuse_merge = None  # the next try would merge
        if service.runs.run(run_id)["hold"] is None:
            service.runs.hold(run_id, by=lead, reason="operator: not tonight")

    service.bridge.sleep = sleep_then_hold
    status, body = service.handle("merge", {"step": "S1"}, lead)
    assert status == 409 and body["code"] == "held" and "not tonight" in body["error"], body
    assert len(fake.gh.merges()) == 1 and fake.gh.pr["state"] == "OPEN", "the first try failed; no second was sent"


def test_an_inbox_answer_during_a_hold_reaches_the_resumed_lead_exactly_once(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker_appears(service, fake, lead, "S1", run_id)
    detail = {"title": "Which store?", "detail": "d", "steps": ["S1"], "blocking": True}
    key = ok(service.handle("escalate", detail, lead))["key"]
    ok(service.handle("status", {}, lead))
    ok(service.handle("hold", {"reason": "operator: wait for my answer"}, lead))
    fake.typed.clear()

    service.inbox.answer(key, "text", "sqlite")  # the operator answers in the inbox while the run is held
    for _ in range(12):
        clock.now += 300
        service.tick()
    assert lead_wakes(fake, lead) == [] and fake.pages == []
    assert any(e["kind"] == "answered" and e["detail"]["decision"] == key for e in service.runs.unwoken(run_id)), "kept"
    assert service.row_fields({"session": lead})["lead"]["hold"]["waiting"]["events"] >= 1, "counted on the row"

    ok(service.handle("resume", {"operator_said": "go on"}, lead))
    for _ in range(3):
        service.tick()
    (wake,) = lead_wakes(fake, lead)
    assert wake.count(f"{key} answered") == 1 and "the hold was lifted" in wake
    assert service.runs.unwoken(run_id) == [], "heard, once"


def test_a_hold_committed_while_the_tick_observes_types_no_wake(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker_appears(service, fake, lead, "S1", run_id)
    ok(service.handle("status", {}, lead))
    fake.typed.clear()
    publish(fake, service.runs.step(run_id, "S1")["branch"])
    observe = service._observe_run

    def hold_midway(run, live, groups, trees):
        changed = observe(run, live, groups, trees)  # the ready event lands, read by a tick that saw no hold
        service.runs.hold(run_id, by=lead, reason="operator: stop")
        return changed

    service._observe_run = hold_midway
    service.tick()
    assert lead_wakes(fake, lead) == [], "the wake reads the hold as stored, not as the tick first read it"
    assert not [i for i in service.typist.pending() if i["kind"] == "wake"]
    assert service.runs.unwoken(run_id), "its events wait for the resume"


# ── the background wait (lead/service.py § THE BACKGROUND WAIT): a lead's wake that needs no pane ────────────


def headless(tmp_path, steps=("S1", "S2")):
    """A lead whose conversation moved to a host with no pane: pane typing is unavailable, only its key works."""
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=steps)
    key = service.key_in(lead)
    fake.drop(lead)
    return service, fake, clock, run_id, key


def wait(service, key, waiter="waiter-one", **body):
    """One `lead wait` request as main.py hands it over; `slice` 0 reads what is committed and never blocks."""
    return raw(service, "wait", {"waiter": waiter, "slice": 0, **body}, None, key)


def news(service, run_id, kind="ready", step="S1"):
    """A synthetic event of the run: what the watcher writes when a worker reports."""
    service.runs.event(run_id, kind, step, {})
    return service.runs.history(run_id, 1)[-1]["id"]


def new_since(text):
    return text.split("NEW SINCE YOUR LAST STATUS", 1)[1].split("\n\nNEXT", 1)[0] if "NEW SINCE" in text else ""


def test_a_wait_reads_what_landed_before_it_was_armed(tmp_path):
    service, fake, _, run_id, key = headless(tmp_path)
    first = news(service, run_id)
    body = ok(wait(service, key, first=True))
    assert body["cursor"] == first and body["event"]["kind"] == "ready" and body["event"]["step_id"] == "S1"
    assert body["text"].startswith(f'<rack-wake run="{run_id}" n="1" cursor="{first}"/> S1 ready')
    assert f"tldrack lead wait --after {first}" in body["text"], "the line names the cursor to re-arm from"
    assert fake.typed == [], "no pane: nothing was typed"
    assert "S1 ready" in new_since(ok(raw(service, "status", {}, None, key))["text"]), "the wait never took the news"


def test_a_wait_wakes_on_an_event_written_while_it_blocks(tmp_path):
    service, _, _, run_id, key = headless(tmp_path)
    answers = []
    blocked = threading.Thread(target=lambda: answers.append(wait(service, key, first=True, slice=10)))
    blocked.start()
    threading.Event().wait(0.3)
    assert blocked.is_alive(), "nothing new: it blocks"
    landed = news(service, run_id, "asked", "S2")
    blocked.join(5)
    assert not blocked.is_alive(), "the event ended the wait well inside its slice"
    assert ok(answers[0])["cursor"] == landed and answers[0][1]["event"]["kind"] == "asked"


def test_only_an_armed_wait_without_other_background_jobs_marks_the_lead_row(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, _ = launch_and_start(service, fake)
    row = {"session": lead, "state": "background", "background_jobs": 1}
    assert "wait_only" not in service.row_fields(row, wait_shell=True)["lead"]
    ok(wait(service, service.key_in(lead), first=True))
    assert service.row_fields(row, wait_shell=True)["lead"]["wait_only"] is True
    assert "wait_only" not in service.row_fields(row)["lead"]
    for jobs in (None, 2):  # unknown count, or a wait plus a background agent
        assert "wait_only" not in service.row_fields({**row, "background_jobs": jobs}, wait_shell=True)["lead"]
    clock.now += WAIT_ARMED_SECONDS
    assert "wait_only" not in service.row_fields(row, wait_shell=True)["lead"]


def test_a_slice_with_no_news_answers_empty_and_keeps_the_waiter_armed(tmp_path):
    service, _, _, run_id, key = headless(tmp_path)
    body = ok(wait(service, key, first=True, slice=0.2))
    assert body["event"] is None and body["cursor"] == 0
    assert service.wait_view(run_id)["armed"], "between two asks of one wait, it is still armed"
    assert "background `tldrack lead wait` is armed" in ok(raw(service, "status", {}, None, key))["text"]


def test_two_successive_waits_hand_over_two_events_in_order_and_leave_new_since_to_status(tmp_path):
    service, _, _, run_id, key = headless(tmp_path)
    a, b = news(service, run_id, "ready", "S1"), news(service, run_id, "ready", "S2")
    one = ok(wait(service, key, "waiter-one", first=True))
    assert one["cursor"] == a
    ok(raw(service, "wait", {"ack": a}, None, key))  # the CLI, once it printed it
    assert not service.wait_view(run_id)["armed"], "the wait that handed off is over"
    two = ok(wait(service, key, "waiter-two", first=True))
    assert two["cursor"] == b, "the checkpoint moved past the first: the second wait hands over the next"
    ok(raw(service, "wait", {"ack": b}, None, key))
    assert ok(wait(service, key, "waiter-three", first=True))["event"] is None, "nothing is handed over twice"
    text = new_since(ok(raw(service, "status", {}, None, key))["text"])
    assert text.index("S1 ready") < text.index("S2 ready"), "status still lists both, in order"
    assert new_since(ok(raw(service, "status", {}, None, key))["text"]) == "", "and only once"


def test_an_event_between_two_waits_is_read_before_the_next_one_blocks(tmp_path):
    service, _, _, run_id, key = headless(tmp_path)
    a = news(service, run_id)
    ok(wait(service, key, "waiter-one", first=True))
    ok(raw(service, "wait", {"ack": a}, None, key))
    b = news(service, run_id, "blocked", "S2")  # nothing is armed now
    started = threading.Event()
    answers = []

    def rearm():
        started.set()
        answers.append(wait(service, key, "waiter-two", first=True, slice=10))

    thread = threading.Thread(target=rearm)
    thread.start()
    thread.join(5)
    assert started.is_set() and not thread.is_alive(), "it returned at once: the event was already committed"
    assert ok(answers[0])["cursor"] == b


def test_the_checkpoint_survives_a_bridge_restart_and_a_waiter_reconnects(tmp_path):
    service, _, clock, run_id, key = headless(tmp_path)
    a = news(service, run_id)
    ok(wait(service, key, "waiter-one", first=True))
    ok(raw(service, "wait", {"ack": a}, None, key))
    b = news(service, run_id, "ready", "S2")
    restarted, _, _ = build(tmp_path, clock)  # a new bridge on the same rack.sqlite and key directory
    assert restarted.runs.wait_cursor(run_id) == a
    body = ok(wait(restarted, key, "waiter-two", first=False))  # an older wait reconnecting
    assert body["cursor"] == b, "after the restart it starts from the stored checkpoint"


def test_a_lost_ack_hands_the_same_event_over_again_and_acks_are_idempotent(tmp_path):
    service, _, _, run_id, key = headless(tmp_path)
    a, b = news(service, run_id), news(service, run_id, "ready", "S2")
    assert ok(wait(service, key, "waiter-one", first=True))["cursor"] == a
    assert ok(wait(service, key, "waiter-one"))["cursor"] == a, "no ack: the same id again, never a gap"
    assert ok(wait(service, key, "waiter-two", first=True))["cursor"] == b, "a was waiter-one's wake: the next news"
    for _ in range(2):
        assert ok(raw(service, "wait", {"ack": b}, None, key))["acked"] == b
    assert ok(raw(service, "wait", {"ack": a}, None, key))["acked"] == b, "an older ack never moves the checkpoint back"
    assert ok(wait(service, key, "waiter-three", first=True, after=a))["event"] is None, "a stale --after replays nothing"
    status, body = raw(service, "wait", {"ack": b + 99}, None, key)
    assert status == 400 and "no event" in body["error"]
    status, body = wait(service, key, "waiter-four", first=True, after=True)
    assert status == 400


def test_a_re_arm_with_after_acks_the_cursor_it_names(tmp_path):
    service, _, _, run_id, key = headless(tmp_path)
    a, b = news(service, run_id), news(service, run_id, "ready", "S2")
    ok(wait(service, key, "waiter-one", first=True))  # handed off; the CLI's ack never arrived
    assert ok(wait(service, key, "waiter-two", first=True, after=a))["cursor"] == b
    assert service.runs.wait_cursor(run_id) == a


def test_another_runs_events_never_reach_this_wait(tmp_path):
    service, fake, _, run_id, key = headless(tmp_path, steps=("S1",))
    other_lead, other_run = launch_and_start(service, fake, steps=("S1",))
    other = news(service, other_run)
    assert ok(wait(service, key, first=True))["event"] is None
    status, _ = raw(service, "wait", {"ack": other}, None, key)
    assert status == 400, "an ack names an event of the waiter's own run"
    assert ok(wait(service, service.key_in(other_lead), "waiter-other", first=True))["cursor"] == other


def test_the_newest_wait_wins_and_an_older_one_is_told_so(tmp_path):
    service, _, clock, run_id, key = headless(tmp_path)
    ok(wait(service, key, "waiter-old", first=True))
    ok(wait(service, key, "waiter-new", first=True))
    gone = ok(wait(service, key, "waiter-old"))
    assert gone["superseded"] and "Nothing to do" in gone["text"]
    assert ok(wait(service, key, "waiter-old", first=True))["superseded"], "a replaced waiter never takes the run back"
    news(service, run_id)
    assert ok(wait(service, key, "waiter-new"))["event"]["kind"] == "ready"


def test_after_a_restart_a_reconnect_takes_the_run_only_from_a_silent_waiter(tmp_path):
    service, _, clock, _, key = headless(tmp_path)
    ok(wait(service, key, "waiter-new", first=True))
    assert ok(wait(service, key, "waiter-reconnect"))["superseded"], "a fresh waiter is armed: the reconnect yields"
    clock.now += WAIT_ARMED_SECONDS
    ok(wait(service, key, "waiter-late"))
    assert "superseded" not in ok(wait(service, key, "waiter-late")), "the armed one went silent: a reconnect takes over"


def test_a_wait_ends_when_its_key_moves_or_its_run_ends(tmp_path):
    service, fake, _, run_id, key = headless(tmp_path, steps=("S1",))

    def blocked_wait(with_key, waiter):
        answers = []
        thread = threading.Thread(target=lambda: answers.append(wait(service, with_key, waiter, first=True, slice=10)))
        thread.start()
        threading.Event().wait(0.2)
        return thread, answers

    thread, answers = blocked_wait(key, "waiter-one")
    ok(service.handle("launch", {"profile": "a", "resume": run_id}, None))  # the run was resumed elsewhere
    thread.join(5)
    assert not thread.is_alive()
    status, body = answers[0]
    assert status == 403 and body["code"] == keys.NO_KEY, "the old conversation's wait loses its authority"

    new_key = service.key_in(fake.spawned[-1]["name"])
    thread, answers = blocked_wait(new_key, "waiter-two")
    ok(raw(service, "abandon", {"step": "S1", "reason": "r"}, None, new_key))
    ok(raw(service, "end", {"report": "done"}, None, new_key))
    thread.join(5)
    assert not thread.is_alive()
    body = ok(answers[0])
    assert body["run"] is None and "no open run" in body["text"], "a wait in flight at the end says so and stops"


def test_a_wait_skips_news_the_lead_already_has(tmp_path):
    service, _, _, run_id, key = headless(tmp_path)
    shown = news(service, run_id)
    ok(raw(service, "status", {}, None, key))
    woken = news(service, run_id, "ready", "S2")
    service.runs.mark_woken([woken])  # a pane line carried it and was proved sent
    assert ok(wait(service, key, first=True))["event"] is None, (shown, woken)


def test_the_lead_acting_after_a_handoff_is_the_receipt_the_pane_path_reads(tmp_path):
    """Pane typing works here too: before the lead is seen awake its pane still gets the wake; after, never."""
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    key = service.key_in(lead)
    next(r for r in fake.rows if r["session"] == lead)["state"] = "busy"  # mid-turn: the pane path holds
    a = news(service, run_id)
    ok(wait(service, key, first=True))
    ok(raw(service, "wait", {"ack": a}, None, key))
    assert service.runs.unwoken(run_id), "a handoff alone proves nothing: the event is still the pane's to wake"
    ok(raw(service, "whoami", {}, None, key))  # the harness woke it: it acts
    assert not service.runs.unwoken(run_id), "now it was heard"
    next(r for r in fake.rows if r["session"] == lead)["state"] = "free"
    fake.typed.clear()
    service.tick()
    assert fake.typed == [], "the pane is not woken for what the wait already brought"
    assert "S1 ready" in new_since(ok(raw(service, "status", {}, None, key))["text"]), "NEW SINCE stays status's"


def test_arming_the_next_wait_is_the_lead_acting_but_a_reconnect_is_not(tmp_path):
    service, _, _, run_id, key = headless(tmp_path)
    a = news(service, run_id)
    ok(wait(service, key, "waiter-one", first=True))
    ok(raw(service, "wait", {"ack": a}, None, key))
    ok(wait(service, key, "waiter-one"))
    assert service.runs.unwoken(run_id), "a reconnect of the same wait is no proof"
    ok(wait(service, key, "waiter-two", first=True))
    assert not service.runs.unwoken(run_id)


def test_events_a_wake_line_carries_stay_that_lines_to_settle(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    key = service.key_in(lead)
    next(r for r in fake.rows if r["session"] == lead)["state"] = "busy"  # the wake line is queued, held
    a = news(service, run_id)
    service.tick()
    assert service.runs.wake_cover(run_id), "a wake line covers it"
    ok(wait(service, key, first=True))
    ok(raw(service, "wait", {"ack": a}, None, key))
    ok(raw(service, "whoami", {}, None, key))
    assert service.runs.unwoken(run_id), "the line's own receipt, or status, settles it: never the wait"


def test_status_says_whether_a_wait_is_armed(tmp_path):
    service, _, _, run_id, key = headless(tmp_path)
    body = ok(raw(service, "status", {}, None, key))
    assert body["wait"] == {"armed": False, "cursor": 0}
    assert "no background wait is armed" in body["text"] and "tldrack lead wait` as a background task" in body["text"]
    ok(wait(service, key, first=True))
    assert ok(raw(service, "status", {}, None, key))["wait"]["armed"]


def test_the_resume_prompt_and_every_lead_prompt_say_to_arm_one_wait(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    fake.drop(lead)
    ok(service.handle("launch", {"profile": "a", "resume": run_id}, None))
    prompt = fake.spawned[-1]["prompt"]
    assert "tldrack lead wait` as a background task (one at a time)" in prompt
    assert "keep `tldrack lead wait` as a background task" in service.hook_prompt(fake.spawned[-1]["name"])


# ── `tldrack lead wait`: the background task itself ────────────────────────────────────────────────────────


@pytest.fixture
def waits(cli, monkeypatch):
    """The CLI fixture with a short slice and no real sleeping."""
    service, fake, wire, shell = cli
    monkeypatch.setattr(lead_cli, "WAIT_SLICE", 0.05)
    slept = []
    monkeypatch.setattr(lead_cli, "sleep", slept.append)
    return service, fake, wire, slept


def test_done_when_a_resumed_lead_handles_two_events_through_background_completion(waits, monkeypatch):
    """The done-when: a resumed lead outside tmux, no pane to type into, two worker reports in a row. Each one
    ends a background `lead wait`, which is the lead's wake: it reads `lead status` once per wake, acts, and
    arms the next wait. It never asks `lead status` without a wake first."""
    service, fake, wire, _ = waits
    lead, run_id = launch_and_start(service, fake, steps=("S1", "S2"))
    for sid in ("S1", "S2"):
        ok(service.handle("spawn", {"step": sid}, lead))
        worker_appears(service, fake, lead, sid, run_id)
    ok(service.handle("status", {}, lead))
    fake.drop(lead)
    resumed = ok(service.handle("launch", {"profile": "a", "resume": run_id}, None))["session"]
    fake.drop(resumed)  # its conversation runs in a background host: no pane
    monkeypatch.setenv(keys.CONVERSATION_ENV, fake.conversations[resumed])
    fake.typed.clear()
    assert "wait: no background wait is armed" in run_cli("status").output, "the resumed lead reads, then arms"
    wire.calls.clear()

    reports = iter(["S1", "S2"])

    def a_worker_reports_mid_wait(path, body=None, **kwargs):
        """A worker reports while the wait blocks: after its first empty slice, never before it was armed."""
        answer = wire(path, body, **kwargs)
        if path == "/lead/wait" and answer.get("event") is None and "ack" not in (body or {}):
            publish(fake, service.runs.step(run_id, next(reports))["branch"])
            service.tick()
        return answer

    monkeypatch.setattr(lead_cli, "bridge_call", a_worker_reports_mid_wait)
    wakes = []
    for _ in range(2):
        woke = run_cli("wait")  # the background task; its exit re-invokes the lead
        assert woke.exit_code == 0 and "<rack-wake" in woke.output, woke.output
        wakes.append(woke.output)
        handled = run_cli("status")  # the lead, re-invoked, handles the wake
        assert "NEW SINCE YOUR LAST STATUS" in handled.output, handled.output
    assert "S1 ready" in wakes[0] and "S2 ready" in wakes[1], wakes

    verbs = [
        path.rsplit("/", 1)[1] + ("-ack" if "ack" in body else "") for path, body, _ in wire.calls if path.startswith("/lead/")
    ]
    for at_, verb in enumerate(verbs):
        if verb == "status":
            assert verbs[at_ - 1] == "wait-ack", f"every status follows a wake, never a poll: {verbs}"
    assert verbs.count("status") == 2 and verbs.count("wait-ack") == 2
    assert fake.typed == [], "no pane was typed into"
    assert service.runs.unwoken(run_id) == [], "both wakes were heard, by status and by the lead acting"


def test_the_cli_rides_out_a_bridge_restart_on_one_waiter(waits, monkeypatch):
    service, fake, wire, slept = waits
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    monkeypatch.setenv(keys.CONVERSATION_ENV, fake.conversations[lead])
    fake.drop(lead)
    outages = [BridgeUnreachable("bridge not reachable: refused"), BridgeRefused("starting", 503, {"ok": False})]
    asked = []

    def restarting(path, body=None, **kwargs):
        """The first ask blocks a slice with no news; the bridge then goes away for two asks and comes back
        with the run's news waiting in its store."""
        if path == "/lead/wait" and "ack" not in (body or {}):
            asked.append(dict(body or {}))
            if len(asked) in (2, 3):
                raise outages[len(asked) - 2]
            if len(asked) == 4:
                news(service, run_id)
        return wire(path, body, **kwargs)

    monkeypatch.setattr(lead_cli, "bridge_call", restarting)
    result = run_cli("wait")
    assert result.exit_code == 0 and "S1 ready" in result.output, result.output
    assert len(asked) == 4 and len({body["waiter"] for body in asked}) == 1, "one waiter across the reconnects"
    assert [body["first"] for body in asked] == [True, False, False, False], "only the lead's own arming is first"
    assert slept == [1.0, 2.0], "it backs off while the bridge is away"
    assert service.runs.wait_cursor(run_id) == service.runs.history(run_id, 1)[-1]["id"]


def test_the_cli_rides_out_a_slow_tmux_and_never_asks_without_its_key(waits, monkeypatch):
    """A lead whose key its pane's lineage names: read as "outside tmux", a slow tmux would send no key, and the
    wait would end on the bridge's refusal."""
    service, fake, wire, slept = waits
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    lineage = service.runs.run(run_id)["lead_identity"]
    keys.write_key(keys.slot_file(service.keys.directory, lineage), service.key_in(lead))
    news(service, run_id)
    says = {"#{session_name}": lead, "#{@vc_lineage}": json.dumps({"id": lineage})}
    slow = list(says)  # each of the two reads times out once

    def tmux(argv, **kwargs):
        field = argv[-1]
        if field in slow:
            slow.remove(field)
            raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
        return subprocess.CompletedProcess(argv, 0, stdout=says[field] + "\n", stderr="")

    monkeypatch.setenv("TMUX_PANE", "%7")
    monkeypatch.setattr(mission_cli.subprocess, "run", tmux)
    monkeypatch.setattr(lead_cli, "own_session", mission_cli.own_session)
    monkeypatch.setattr(lead_cli, "own_lineage", mission_cli.own_lineage)
    result = run_cli("wait")
    assert result.exit_code == 0 and "S1 ready" in result.output, result.output
    assert slow == [] and slept == [1.0, 2.0], "both slow reads were waited out"
    assert all(keys.KEY_HEADER in headers for _, _, headers in wire.calls), "it never asked as nobody"


def test_a_slow_tmux_during_a_bind_is_not_the_bridges_refusal(monkeypatch):
    def bridge(path, body=None, **_kwargs):
        raise BridgeRefused("needs the lead's key", 403, {"ok": False, "code": keys.NO_KEY})

    def slow_bind():
        raise TmuxSilent("tmux did not answer")

    monkeypatch.setattr(lead_cli, "bridge_call", bridge)
    monkeypatch.setattr(lead_cli, "bind_call", slow_bind)
    monkeypatch.setattr(lead_cli, "own_lineage", lambda: None)
    in_pane(monkeypatch, "lead-one")
    with pytest.raises(TmuxSilent):
        lead_cli.lead_call("/lead/wait", {})


def test_the_cli_stops_on_a_refusal_and_on_a_superseded_wait(waits, monkeypatch):
    service, fake, wire, slept = waits
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    monkeypatch.setenv(keys.CONVERSATION_ENV, fake.conversations[lead])
    fake.drop(lead)
    ok(service.handle("launch", {"profile": "a", "resume": run_id}, None))  # this conversation's key is gone
    result = CliRunner().invoke(lead_cli.lead, ["wait"])
    assert result.exit_code == 1 and "lead's key" in result.output and slept == [], "refused for good: no retry"
    monkeypatch.setenv(keys.CONVERSATION_ENV, fake.conversations[fake.spawned[-1]["name"]])
    real = lead_cli.bridge_call
    monkeypatch.setattr(
        lead_cli,
        "bridge_call",
        lambda path, body=None, **kw: (
            {"ok": True, "run": run_id, "superseded": True, "text": "newer"} if path == "/lead/wait" else real(path, body, **kw)
        ),
    )
    result = run_cli("wait")
    assert result.exit_code == 0 and result.output.strip() == "newer"


def test_the_cli_gives_up_at_its_timeout_with_a_line_to_re_arm(waits, monkeypatch):
    service, fake, _, _ = waits
    lead, _ = launch_and_start(service, fake, steps=("S1",))
    monkeypatch.setenv(keys.CONVERSATION_ENV, fake.conversations[lead])
    result = run_cli("wait", "--timeout", "0.1")
    assert result.exit_code == 0 and "no news for 0s: re-arm" in result.output


def test_an_unreachable_bridge_is_its_own_refusal(monkeypatch):
    monkeypatch.setenv("TLDRACK_STATUS_PORT", "1")  # nothing listens on port 1
    with pytest.raises(BridgeUnreachable):
        mission_call("/lead/wait", {}, timeout=1)


# ── one event, one wake (lead/service.py § THE BACKGROUND WAIT, 7): a lead in its pane with a wait armed ─────


def in_rack(tmp_path):
    """A lead in its own rack pane, free, with its background wait armed: both wake paths are live."""
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1", "S2"))
    key = service.key_in(lead)
    ok(raw(service, "status", {}, None, key))
    assert ok(wait(service, key, "waiter-one", first=True))["event"] is None  # armed, blocking in the background
    fake.typed.clear()
    return service, fake, clock, lead, run_id, key


def pane_wakes(fake):
    return [line for _, line in fake.typed if line.startswith("<rack-wake")]


def lead_row(fake, lead):
    return next(r for r in fake.rows if r["session"] == lead)


def test_an_armed_wait_and_the_pane_wake_the_lead_once_per_event(tmp_path):
    service, fake, clock, lead, run_id, key = in_rack(tmp_path)
    handoffs = []
    for step_id in ("S1", "S2"):
        landed = news(service, run_id, "ready", step_id)
        service.tick()  # the watcher ticks before the wait reads: the armed wait has it
        body = ok(wait(service, key, "waiter-one" if step_id == "S1" else "waiter-after-S1"))
        handoffs.append(body["cursor"])
        ok(raw(service, "wait", {"ack": landed}, None, key))
        service.tick()
        ok(raw(service, "status", {}, None, key))  # the harness re-invoked the lead: it handles the wake
        ok(wait(service, key, f"waiter-after-{step_id}", first=True))  # and re-arms before it ends its turn
        for _ in range(4):
            clock.now += 20
            assert ok(wait(service, key, f"waiter-after-{step_id}"))["event"] is None  # its next ask, a slice later
            service.tick()
    assert len(handoffs) == 2 and pane_wakes(fake) == [], "two events, two wakes, all through the wait"


def test_a_lead_that_never_acts_after_a_handoff_gets_the_pane_wake_after_the_grace(tmp_path):
    service, fake, clock, _, run_id, key = in_rack(tmp_path)
    landed = news(service, run_id)
    ok(wait(service, key, "waiter-two", first=True))
    ok(raw(service, "wait", {"ack": landed}, None, key))
    clock.now += WAIT_GRACE_SECONDS - 1
    service.tick()
    assert pane_wakes(fake) == [], "inside the grace the wait's handoff is the wake"
    clock.now += 2
    service.tick()
    service.tick()
    assert len(pane_wakes(fake)) == 1 and "S1 ready" in pane_wakes(fake)[0], "the harness never woke it: the pane does, once"


def test_a_lead_mid_turn_after_a_handoff_keeps_the_pane_quiet(tmp_path):
    service, fake, clock, lead, run_id, key = in_rack(tmp_path)
    lead_row(fake, lead)["state"] = "busy"  # it is working through something long, with no lead verb
    landed = news(service, run_id)
    ok(wait(service, key, "waiter-two", first=True))
    ok(raw(service, "wait", {"ack": landed}, None, key))
    for _ in range(10):
        clock.now += 60
        service.tick()
    lead_row(fake, lead)["state"] = "free"  # the turn ends; its harness re-invokes it with the wait's exit
    service.tick()
    assert pane_wakes(fake) == [], "the grace runs from the lead's last turn, not from the handoff"


def test_a_pane_line_not_yet_typed_gives_its_events_to_the_wait(tmp_path):
    service, fake, clock, lead, run_id, key = in_rack(tmp_path)
    service._waiters.pop(run_id)  # no wait armed when the event lands
    lead_row(fake, lead)["state"] = "busy"
    landed = news(service, run_id)
    service.tick()
    assert service.runs.wake_cover(run_id), "the pane path queued a line, held while the lead works"
    ok(wait(service, key, "waiter-two", first=True))  # the lead arms its wait: the event goes with it
    ok(raw(service, "wait", {"ack": landed}, None, key))
    lead_row(fake, lead)["state"] = "free"
    service.tick()
    assert pane_wakes(fake) == [] and not service.runs.wake_cover(run_id), "the untyped line was dropped"
    (line,) = service.typist.lines([1]).values() if service.typist.lines([1]) else [None]
    assert line is None or line["dropped"] == "handed to the lead's background wait"


def test_the_wait_passes_over_an_event_a_pane_line_just_typed(tmp_path):
    service, fake, clock, lead, run_id, key = in_rack(tmp_path)
    service._waiters.pop(run_id)
    lead_row(fake, lead)["state"] = "busy"
    news(service, run_id)
    service.tick()
    (wake_id,) = service.runs.wake_cover(run_id)
    with service.runs.db.write() as conn:  # its keys went in; its Enter is not proved yet
        conn.execute("UPDATE typed_queue SET typed_at = ? WHERE id = ?", (clock.now, wake_id))
    assert ok(wait(service, key, "waiter-two", first=True))["event"] is None, "that line is the lead's wake for it"
    clock.now += WAIT_GRACE_SECONDS
    assert ok(wait(service, key, "waiter-three", first=True))["event"]["kind"] == "ready", "an unproved line stops counting"


# ── review of PR 213: who may wait, adoption mid-wait, the handoff race, the slice ─────────────────────────


def test_a_wait_needs_the_leads_key_never_a_pane_or_a_workers_shell(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    asks = {"waiter": "waiter-one", "slice": 0, "first": True}
    for session, pane in ((None, None), (lead, at(lead)), (lead, None), (worker, at(worker))):
        status, body = raw(service, "wait", asks, session, None, pane)
        assert status == 403 and body["code"] == keys.NO_KEY, (session, pane, body)
    status, body = raw(service, "wait", asks, worker, service.key_in(lead), at(worker))
    assert status == 403 and "another agent of the rack" in body["error"], "a lead's key from a worker's shell"
    assert not service.wait_view(run_id)["armed"], "no refused ask armed anything"


def test_an_adoption_mid_wait_ends_the_gone_leads_wait_and_the_adopter_waits_from_the_checkpoint(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1", "S2"))
    old_key = service.key_in(lead)
    a = news(service, run_id)
    ok(wait(service, old_key, "waiter-old", first=True))
    ok(raw(service, "wait", {"ack": a}, None, old_key))
    fake.drop(lead)
    answers = []
    thread = threading.Thread(target=lambda: answers.append(wait(service, old_key, "waiter-old-2", first=True, slice=10)))
    thread.start()
    threading.Event().wait(0.2)
    adopter = ok(service.handle("launch", {"profile": "auto"}, None))["session"]
    ok(raw(service, "adopt", {"run": run_id}, adopter, service.key_in(adopter), at(adopter)))
    b = news(service, run_id, "ready", "S2")  # wakes the blocked wait: its key is no longer current
    thread.join(5)
    assert not thread.is_alive() and answers[0][0] == 403 and answers[0][1]["code"] == keys.NO_KEY
    body = ok(wait(service, service.key_in(adopter), "waiter-adopter", first=True))
    assert body["cursor"] == b, "the adopter starts from the run's checkpoint: nothing handed twice, nothing lost"


def test_a_wait_armed_mid_answer_never_makes_two_waiters_hand_over_one_event(tmp_path, monkeypatch):
    service, _, _, run_id, key = headless(tmp_path)
    ok(wait(service, key, "waiter-old", first=True))
    landed = news(service, run_id)
    read = service.runs.next_wake

    def a_newer_wait_arms_between_the_read_and_the_answer(run, cursor):
        event = read(run, cursor)
        monkeypatch.setattr(service.runs, "next_wake", read)
        assert service._arm(run_id, "waiter-new", True)
        return event

    monkeypatch.setattr(service.runs, "next_wake", a_newer_wait_arms_between_the_read_and_the_answer)
    old = ok(wait(service, key, "waiter-old"))
    new = ok(wait(service, key, "waiter-new"))
    assert old.get("superseded") and "event" not in old, "the older wait answers nothing"
    assert new["cursor"] == landed, "the newer one hands it over: exactly one handoff"


def test_an_event_one_wait_handed_over_is_not_handed_by_the_next_until_its_grace_ends(tmp_path):
    service, _, clock, run_id, key = headless(tmp_path)
    landed = news(service, run_id)
    assert ok(wait(service, key, "waiter-one", first=True))["cursor"] == landed  # its ack is not in yet
    assert ok(wait(service, key, "waiter-one", first=False))["cursor"] == landed, (
        "the same waiter asking again (its answer was lost on the way) gets it again"
    )
    assert ok(wait(service, key, "waiter-two", first=True))["event"] is None, "the first one's exit is the wake"
    clock.now += WAIT_GRACE_SECONDS
    assert ok(wait(service, key, "waiter-three", first=True))["cursor"] == landed, "an ack that never came: handed again"


@pytest.mark.parametrize("slice_", [float("nan"), float("inf"), float("-inf"), -1, "5", True, None])
def test_a_slice_is_a_finite_number_of_seconds(tmp_path, slice_):
    service, _, _, run_id, key = headless(tmp_path)
    status, body = raw(service, "wait", {"waiter": "waiter-one", "slice": slice_, "first": True}, None, key)
    assert status == 400 and "finite number" in body["error"], body
    assert not service.wait_view(run_id)["armed"]


def test_a_slice_past_the_cap_is_held_to_it(tmp_path):
    service, _, _, run_id, key = headless(tmp_path)
    landed = news(service, run_id)
    assert ok(wait(service, key, "waiter-one", first=True, slice=1e9))["cursor"] == landed


def test_a_lead_acting_on_the_operators_grant_is_heard_too(tmp_path):
    """A lead on a REKEY pane grant has no key: its pane's verbs still count as the lead acting."""
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    legacy(service, fake, lead)
    rekey(service, lead)
    landed = news(service, run_id)
    asks = {"waiter": "waiter-one", "slice": 0, "first": True}
    assert ok(raw(service, "wait", asks, lead, None, at(lead)))["cursor"] == landed
    ok(raw(service, "wait", {"ack": landed}, lead, None, at(lead)))
    assert service.runs.awake_due(run_id)
    ok(raw(service, "whoami", {}, lead, None, at(lead)))
    assert not service.runs.awake_due(run_id) and service.runs.unwoken(run_id) == []


def test_arming_the_next_wait_tells_the_page_when_it_settles_a_handoff(tmp_path):
    service, _, _, run_id, key = headless(tmp_path)
    changes = []
    service.bridge.on_change = lambda: changes.append(1)
    landed = news(service, run_id)
    ok(wait(service, key, "waiter-one", first=True))
    ok(raw(service, "wait", {"ack": landed}, None, key))
    changes.clear()
    ok(wait(service, key, "waiter-two", first=True))
    assert changes and service.runs.unwoken(run_id) == [], "the events it heard changed what the page shows"


# ── the stall clock (§ THE BACKGROUND WAIT, 8; lead/stall.py): a lead its wait serves is not overdue ─────────


def tick_for(service, clock, seconds, *, every=60, working=None):
    """The watcher ticking `seconds` on; `working` is a lead harness relaying a tool call each tick."""
    for _ in range(int(seconds // every)):
        clock.now += every
        if working is not None:
            working()
        service.tick()


def stalled(service):
    (run,) = service.state_view()["runs"]
    return run["stalled"]


def test_a_lead_only_its_wait_serves_is_never_stalled_by_a_long_turn(tmp_path):
    service, fake, clock, run_id, key = headless(tmp_path)
    conversation = next(iter(fake.conversations.values()))
    tool_call = lambda: service.hook_tool_keyed({"session_id": conversation, "tool_name": "Bash"})  # noqa: E731
    first = news(service, run_id)
    ok(wait(service, key, "waiter-one", first=True))
    ok(raw(service, "wait", {"ack": first}, None, key))
    ok(raw(service, "status", {}, None, key))  # awake: its turn starts
    news(service, run_id, "ready", "S2")  # lands mid-turn: no wait is armed until the turn ends
    tick_for(service, clock, 3 * service.stall_seconds, working=tool_call)
    assert stalled(service) is None and fake.pages == [], "a lead working its turn is not overdue"
    assert "background wait" in service.state_view()["runs"][0]["wake"]["reason"]

    # The turn ends: the next wait hands the news over, and the lead acting on it is the receipt.
    second = ok(wait(service, key, "waiter-two", first=True))["cursor"]
    ok(raw(service, "wait", {"ack": second}, None, key))
    tick_for(service, clock, 60)
    ok(raw(service, "status", {}, None, key))
    tick_for(service, clock, 3 * service.stall_seconds)
    assert stalled(service) is None and fake.pages == [] and service.runs.unwoken(run_id) == []


def test_a_lead_whose_harness_never_comes_back_after_its_handoff_still_stalls_and_pages(tmp_path):
    service, fake, clock, run_id, key = headless(tmp_path)
    landed = news(service, run_id)
    ok(wait(service, key, "waiter-one", first=True))
    ok(raw(service, "wait", {"ack": landed}, None, key))  # handed over; the harness never re-invokes the lead
    tick_for(service, clock, WAIT_GRACE_SECONDS + service.stall_seconds - 60)
    assert stalled(service) is None, "the grace, then a full threshold of deliverable time"
    tick_for(service, clock, 120)
    episode = stalled(service)
    assert episode is not None and episode["reason"] == stall.NO_LEAD and len(fake.pages) == 1
    tick_for(service, clock, 30 * 60)
    assert len(fake.pages) == 1, "one page per episode"


def test_an_armed_wait_holds_the_clock_until_its_harness_stops_asking(tmp_path):
    service, fake, clock, run_id, key = headless(tmp_path)
    ok(wait(service, key, "waiter-one", first=True))  # armed, with nothing to hand over yet
    service.runs.event(run_id, "ready", "S1", {})
    service._waiters[run_id] = ("waiter-one", clock.now)  # its harness asked a moment ago, mid-slice
    service.tick()
    assert service.state_view()["runs"][0]["wake"]["reason"] == stall.WAIT_HOLDS
    tick_for(service, clock, WAIT_GRACE_SECONDS + service.stall_seconds + 120)  # the harness died: nobody asks
    assert stalled(service) is not None and len(fake.pages) == 1


def test_deliverable_is_one_predicate_over_the_turn_and_the_wait():
    turns = ("busy", "background", "attention")
    assert stall.deliverable(None, False, turns), "no lead and no wait: nobody will hear it"
    assert not stall.deliverable(None, True, turns)
    assert stall.deliverable({"state": "free"}, False, turns)
    assert not stall.deliverable({"state": "busy"}, False, turns)
    assert not stall.deliverable({"state": "free"}, True, turns)
    assert stall.why_unheard(None, None, turns, True) == stall.WAIT_HOLDS
    assert stall.why_unheard(None, None, turns) == stall.NO_LEAD


# ── a held run's wait (lead/service.py § THE BACKGROUND WAIT, 9; lead/runs.py § A HELD RUN) ──────────────────


def test_a_held_runs_wait_says_held_hands_over_nothing_and_the_resume_is_its_one_wake(tmp_path):
    service, fake, clock, run_id, key = headless(tmp_path)
    assert ok(wait(service, key, first=True))["event"] is None  # armed, nothing yet
    before = news(service, run_id, "ready", "S1")
    ok(raw(service, "hold", {"reason": "operator: stop for the night"}, None, key))

    told = ok(wait(service, key, first=True))
    assert told["event"] is None and told["held"]["reason"] == "operator: stop for the night"
    assert told["text"].startswith(f"HELD: {run_id} is held since") and "hands over nothing" in told["text"]
    news(service, run_id, "asked", "S2")  # a worker keeps working through the night
    keeps_asking = lambda: ok(wait(service, key))  # noqa: E731 - the CLI's reconnects, one slice each
    tick_for(service, clock, 8 * 3600, working=keeps_asking)
    slice_ = ok(wait(service, key))
    assert slice_["event"] is None and slice_["held"], "every slice says held, and hands nothing over"
    assert stalled(service) is None and fake.pages == [] and fake.typed == [], "no wake, no stall, no page"
    assert service.state_view()["runs"][0]["wake"]["reason"] == stall.HELD, "held, not 'the wait has it'"
    assert [e["kind"] for e in service.runs.unwoken(run_id)] == ["ready", "asked"], "the news waits, unheard"

    ok(raw(service, "resume", {"operator_said": "go on"}, None, key))
    handed = ok(wait(service, key))
    assert handed["event"]["kind"] == "hold_lifted" and "held" not in handed, "the resume ends the wait: one wake"
    assert handed["event"]["id"] > before and 'the operator said "go on"' in handed["text"]
    ok(raw(service, "wait", {"ack": handed["cursor"]}, None, key))
    text = new_since(ok(raw(service, "status", {}, None, key))["text"])
    assert "S1 ready" in text and "S2" in text and "the hold was lifted" in text, "status carries all that waited"
    assert ok(wait(service, key, "waiter-two", first=True))["event"] is None, "and nothing is handed over twice"


def test_the_stall_clock_starts_at_the_resume_even_with_a_wait_armed_all_through_the_hold(tmp_path):
    service, fake, clock, run_id, key = headless(tmp_path)
    ok(wait(service, key, first=True))
    news(service, run_id)
    ok(raw(service, "hold", {"reason": "operator: pause"}, None, key))
    tick_for(service, clock, 6 * 3600, working=lambda: ok(wait(service, key)))
    ok(raw(service, "resume", {"operator_said": "resume"}, None, key))
    handed = ok(wait(service, key))
    ok(raw(service, "wait", {"ack": handed["cursor"]}, None, key))  # handed over; the harness never comes back
    tick_for(service, clock, WAIT_GRACE_SECONDS + service.stall_seconds - 60)
    assert stalled(service) is None, "the six held hours are not stall time: the clock starts at the resume"
    tick_for(service, clock, 120)
    assert stalled(service) is not None and len(fake.pages) == 1


def test_a_hold_landing_between_a_waits_read_and_its_handoff_hands_nothing_over(tmp_path, monkeypatch):
    service, _, _, run_id, key = headless(tmp_path)
    ok(wait(service, key, first=True))
    news(service, run_id)
    read = service.runs.next_wake

    def held_meanwhile(run, cursor):
        event = read(run, cursor)
        monkeypatch.setattr(service.runs, "next_wake", read)
        service.runs.hold(run_id, by=None, reason="operator: stop")
        return event

    monkeypatch.setattr(service.runs, "next_wake", held_meanwhile)
    body = ok(wait(service, key))
    assert body["event"] is None and body["held"], "the claim read the hold: the event waits for the resume"
    assert service.runs.wait_cursor(run_id) == 0 and len(service.runs.unwoken(run_id)) == 1


def test_a_held_lead_in_its_pane_with_a_wait_armed_hears_nothing_until_one_wake_at_the_resume(tmp_path):
    service, fake, clock, lead, run_id, key = in_rack(tmp_path)
    ok(raw(service, "hold", {"reason": "operator: stop"}, None, key))
    news(service, run_id)
    tick_for(service, clock, 3600, working=lambda: ok(wait(service, key)))
    assert pane_wakes(fake) == [], "neither path wakes a held lead"
    ok(raw(service, "resume", {"operator_said": "go"}, None, key))
    service.tick()
    handed = ok(wait(service, key))
    ok(raw(service, "wait", {"ack": handed["cursor"]}, None, key))
    service.tick()
    ok(raw(service, "status", {}, None, key))
    tick_for(service, clock, 600)
    assert handed["event"] is not None and pane_wakes(fake) == [], "the wait's exit was the one wake"


def test_the_cli_says_a_held_wait_is_held_and_keeps_blocking(waits, monkeypatch):
    service, fake, _, _ = waits
    lead, _ = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("hold", {"reason": "operator: stop"}, lead))
    monkeypatch.setenv(keys.CONVERSATION_ENV, fake.conversations[lead])
    result = run_cli("wait", "--timeout", "0.3")
    assert result.exit_code == 0 and "hands over nothing while it is held" in result.output
    assert "no news for 0s" in result.output and "<rack-wake" not in result.output, "no event, no wake"
