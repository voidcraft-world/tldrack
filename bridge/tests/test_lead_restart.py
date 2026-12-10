"""Restart: end the lead mid-run, start a fresh one on the same run, and it resumes without
re-spawning a finished step — because the run lives in rack.sqlite, not in the lead's conversation."""

import json
import stat

import click
import pytest
from click.testing import CliRunner

from lead_fakes import build, worker_appears, launch_and_start, ok, publish
from tldrack.lead import cli as lead_cli
from tldrack.lead import keys
from tldrack.lead.service import LeadService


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


# ── a lead's key (lead/keys.py): the authority that follows the conversation, not the pane ─────────────────


def raw(service, verb, payload, session, key):
    """The service exactly as main.py reaches it: the pane's session and the header's key, nothing filled in."""
    return LeadService.handle(service, verb, payload, session, key)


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
        status, body = raw(service, verb, payload, lead, None)
        assert status == 403 and "no key" in body["error"], (verb, body)
    status, body = raw(service, "status", {}, None, None)
    assert status == 403 and "no lead's authority" in body["error"]
    status, body = raw(service, "status", {}, lead, "x" * 43)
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
    ok(raw(service, "adopt", {"run": run_id}, adopter, launch_key))

    for key in (old_key, launch_key):
        status, body = raw(service, "status", {}, None, key)
        assert status == 403 and "not current" in body["error"], body
    assert keys.read_key(service.keys.directory, old_conversation) is None, "its file is gone too"
    new_key = service.key_in(adopter)
    assert new_key not in (old_key, launch_key)
    assert ok(raw(service, "status", {}, None, new_key))["run"] == run_id
    assert service.keys.record(service.runs.run(run_id)["lead_identity"])["generation"] == 2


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
    fake.spawn = lambda *args, **kwargs: (503, {"error": "no CLI"})
    service.bridge.spawn = fake.spawn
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
    status, body = raw(service, "cap", {"parallel": 2}, lead_b, key_a)
    assert status == 403 and "another agent" in body["error"], "lead A's key from lead B's pane is a leaked key"


def test_a_worker_neither_holds_nor_borrows_a_lead_key(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    assert service.key_in(worker) is None
    status, body = raw(service, "status", {}, worker, service.key_in(lead))
    assert status == 403 and "another agent" in body["error"]
    assert ok(service.handle("brief", {}, worker))["text"], "a worker's own verbs stay on its pane"


def test_a_lead_key_never_reaches_a_worker_or_operator_verb(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, _ = launch_and_start(service, fake, steps=("S1",))
    key = service.key_in(lead)
    for verb, whose in (
        ("brief", "a worker's"),
        ("ready", "a worker's"),
        ("launch", "the operator's"),
        ("models", "the operator's"),
    ):
        status, body = raw(service, verb, {"profile": "auto"}, None, key)
        assert status == 403 and whose in body["error"], (verb, body)
    status, body = raw(service, "merge-mode", {"lead": lead, "merge": "auto"}, None, key)
    assert status == 403 and service.runs.merge_mode(service.runs.runs()[0]["lead_identity"]) == "manual"


def test_end_revokes_the_key_and_no_rebind_brings_it_back(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    key, conversation = service.key_in(lead), fake.conversations[lead]
    ok(service.handle("abandon", {"step": "S1", "reason": "done otherwise"}, lead))
    ok(service.handle("end", {"report": "r"}, lead))
    assert raw(service, "status", {}, None, key)[0] == 403
    assert keys.read_key(service.keys.directory, conversation) is None
    status, body = raw(service, "bind", {"conversation": conversation}, lead, None)
    assert status == 409 and "ended" in body["error"]


def test_a_lead_launched_before_keys_gets_one_through_a_verified_rebind(tmp_path):
    service, fake, _ = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    conversation = fake.conversations[lead]
    with service.keys.db.write() as conn:  # what a lead launched before rack_db.py V8 looks like
        conn.execute("DELETE FROM lead_keys")
    keys.key_file(service.keys.directory, conversation).unlink()
    assert raw(service, "status", {}, lead, None)[0] == 403

    del fake.conversations[lead]  # its hooks never said which conversation it runs
    assert raw(service, "bind", {"conversation": conversation}, lead, None)[0] == 409
    fake.conversations[lead] = conversation
    other = "0" * 8 + "-0000-4000-8000-" + "0" * 12
    status, body = raw(service, "bind", {"conversation": other}, lead, None)
    assert status == 403 and "not the conversation" in body["error"], "a claim the pane's hooks contradict"
    fake.row("vc-7", "77777777-7777-4777-8777-777777777777")
    fake.conversations["vc-7"] = other
    assert raw(service, "bind", {"conversation": other}, "vc-7", None)[0] == 403, "not a lead"
    assert raw(service, "bind", {"conversation": conversation}, lead, "y" * 43)[0] == 403, "bind never takes a key"

    ok(raw(service, "bind", {"conversation": conversation}, lead, None))
    assert ok(raw(service, "status", {}, None, service.key_in(lead)))["run"] == run_id
    assert [e["kind"] for e in service.runs.history(run_id, 50)].count("rebound") == 1


# ── the CLI: `tldrack lead` finds the key by itself, in tmux or not ─────────────────────────────────────────────


class Wire:
    """`mission_cli.call` replaced by the service, as main.py would hand it a request: the body's session
    (the CLI's pane) and the key header."""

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
        status, answer = raw(self.service, path.rsplit("/", 1)[1], body, body.get("session"), headers.get(keys.KEY_HEADER))
        if status >= 400:
            raise click.ClickException(answer["error"])
        return answer


@pytest.fixture
def cli(tmp_path, monkeypatch):
    service, fake, _ = build(tmp_path)
    monkeypatch.setattr(keys, "key_dir", lambda: service.keys.directory)
    wire = Wire(service)
    monkeypatch.setattr(lead_cli, "bridge_call", wire)
    for name in ("TMUX", "TMUX_PANE"):
        monkeypatch.delenv(name, raising=False)
    return service, fake, wire


def run_cli(*args):
    return CliRunner().invoke(lead_cli.lead, list(args), catch_exceptions=False)


def test_the_cli_reads_status_with_both_tmux_variables_unset(cli, monkeypatch):
    service, fake, wire = cli
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    fake.drop(lead)
    monkeypatch.setenv(keys.CONVERSATION_ENV, fake.conversations[lead])
    result = run_cli("status")
    assert result.exit_code == 0 and run_id in result.output, result.output
    path, body, headers = wire.calls[0]
    assert path == "/lead/status" and "session" not in body and keys.KEY_HEADER in headers
    assert [p for p, _, _ in wire.calls if p == "/lead/bind"] == [], "no pane: nothing to bind from"
    assert run_cli("whoami").output.startswith(run_id)


def test_the_cli_binds_a_legacy_lead_by_itself_from_its_pane(cli, monkeypatch):
    service, fake, wire = cli
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    conversation = fake.conversations[lead]
    with service.keys.db.write() as conn:
        conn.execute("DELETE FROM lead_keys")
    keys.key_file(service.keys.directory, conversation).unlink()
    monkeypatch.setattr(lead_cli, "own_session", lambda: lead)
    monkeypatch.setattr(lead_cli, "require_session", lambda: lead)
    monkeypatch.setenv(keys.CONVERSATION_ENV, conversation)
    result = run_cli("status")
    assert result.exit_code == 0 and run_id in result.output, result.output
    assert [p for p, _, _ in wire.calls][:2] == ["/lead/bind", "/lead/status"]
    assert "session" in wire.calls[1][1] and keys.KEY_HEADER in wire.calls[1][2]


def test_a_key_is_never_printed_typed_or_logged(cli, monkeypatch, capsys):
    service, fake, wire = cli
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    first = service.key_in(lead)
    seen = {first}
    monkeypatch.setenv(keys.CONVERSATION_ENV, fake.conversations[lead])
    outputs = [run_cli("status").output, run_cli("whoami", "--json").output]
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
            json.dumps(wire.calls[0][1]),
            events,
            captured.out,
            captured.err,
        ]
    )
    assert len(seen) == 3 and None not in seen
    assert not [key for key in seen if key in haystack]
