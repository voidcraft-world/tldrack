"""Measure a normal lead's behavior through the keyed CLI without driving a worker on its behalf."""

import json

import pytest

from lead_fakes import build, launch_and_start, ok
from test_lead_advance import published
from test_lead_restart import cli as cli, raw, run_cli
from tldrack.lead import advance, keys
from tldrack.lead import cli as lead_cli


def report(*args):
    answer = run_cli("shadow", *args, "--json")
    assert answer.exit_code == 0, answer.output
    data = json.loads(answer.output)
    assert data["merge_wakes"] == data["eligible"] + data["stopped"]
    assert data["stopped"] == sum(data["stop_reasons"].values())
    assert data["eligible"] == sum(data[key] for key in ("pending", "no_action", "matched", "diverged"))
    return data


def merged(cli, monkeypatch, *, in_pane=False):
    service, fake, _, _ = cli
    lead, run, branch = published(cli, monkeypatch)
    assert report("start", run)["active"]
    if not in_pane:
        fake.drop(lead)
    fake.worktree.worker(branch)["pr_state"] = "merged"
    fake.gh.pr.update(state="MERGED", mergeCommit={"oid": "d" * 40})
    service.tick()
    return lead, run


def test_measurement_is_off_and_a_control_or_read_never_takes_news(cli, monkeypatch):
    service, fake, _, _ = cli
    lead, run = launch_and_start(service, fake)
    monkeypatch.setenv(keys.CONVERSATION_ENV, fake.conversations[lead])
    service.runs.event(run, "merged", "S1")
    assert not report()["active"]
    assert not service.shadow.active(run)
    assert run_cli("shadow", "start").exit_code == 2
    assert run_cli("shadow", "report", run).exit_code == 2
    assert run_cli("shadow", "start", "wrong").exit_code == 1
    assert raw(service, "shadow", {}, None, None, None)[0] == 403
    assert service.handle("shadow", {"action": "anything"}, lead)[0] == 400
    assert report("start", run)["active"]
    assert service.runs.unwoken(run)
    assert run_cli("status").exit_code == 0
    assert report()["merge_wakes"] == 0, "news from before opting in is excluded"
    assert run_cli("advance", "--apply", run).exit_code == 1
    choice = ok(service.handle("advance", {}, lead))["actions"][0]
    assert service.handle("advance", {"apply": run, "action": choice}, lead)[0] == 409
    assert run_cli("wait", "--advance", run).exit_code == 1
    assert not fake.worktree.creates
    assert not report("stop", run)["active"]
    assert run_cli("advance", "--apply", run, "--limit", "1").exit_code == 0


def test_wait_measures_before_its_ack_and_status_reads_do_not_duplicate_or_act(cli, monkeypatch):
    service, fake, wire, _ = cli
    lead, run = merged(cli, monkeypatch)
    seen = []

    def observe(path, body=None, **kwargs):
        if path == "/lead/wait" and "ack" in body:
            assert service.runs.wait_cursor(run) == 0
            seen.append(service.shadow.report(run)["pending"])
        return wire(path, body, **kwargs)

    monkeypatch.setattr(lead_cli, "bridge_call", observe)
    result = run_cli("wait", "--json")
    assert result.exit_code == 0 and json.loads(result.output)["event"]["kind"] == "merged", result.output
    assert seen == [1]
    assert report()["pending"] == 1
    first = run_cli("status")
    assert first.exit_code == 0 and "NEXT" in first.output
    assert run_cli("status").exit_code == 0
    assert run_cli("advance").exit_code == 0
    assert report("start", run)["merge_wakes"] == 1, "repeating start is idempotent"
    assert not any(p in wire.paths() for p in ("/lead/close", "/lead/spawn", "/lead/merge"))
    assert service.runs.step(run, "S1")["state"] == "published"
    assert run_cli("close", "unknown").exit_code == 1
    assert report()["pending"] == 1
    service.shadow._now = lambda: 1_900_000_002.5
    assert run_cli("close", "S1").exit_code == 0
    assert run_cli("spawn", "S2").exit_code == 0
    result = report()
    assert result["matched"] == 1 and result["diverged"] == 0
    assert result["matched_status_bytes"] == len(first.output.rstrip("\n").encode())
    assert result["matched_elapsed_ms"] == 2500
    assert "1 eligible = 1 matched" in run_cli("shadow").output


def test_typed_wake_preview_precedes_delivery_and_the_first_real_choice_wins(cli, monkeypatch):
    service, fake, _, _ = cli
    lead, run = merged(cli, monkeypatch, in_pane=True)
    seen = []
    original = advance.preview

    def preview(current, view, news):
        assert current["id"] == run and all(not e["delivered_at"] for e in news)
        with service.runs.db.read() as conn:
            assert conn.execute("SELECT delivered_at FROM lead_events WHERE id=?", (news[0]["id"],)).fetchone()[0] is None
        seen.append([e["kind"] for e in news])
        return original(current, view, news)

    monkeypatch.setattr(advance, "preview", preview)
    assert run_cli("status").exit_code == 0
    assert seen == [["merged"]]
    assert run_cli("cap", "1").exit_code == 0
    assert run_cli("close", "S1").exit_code == 0
    assert report()["diverged"] == 1 and report()["matched"] == 0


def test_mixed_waking_news_is_one_stop_without_persisting_any_content(cli, monkeypatch):
    service, fake, _, _ = cli
    lead, run = merged(cli, monkeypatch)
    service.runs.event(run, "merged", "S1", {"pr": "example-private-url"})
    service.runs.event(run, "blocked", "S2", {"reason": "example-private-message"})
    assert run_cli("status").exit_code == 0
    info = report()
    assert info["stop_reasons"] == {"other_news": 1} and info["eligible"] == 0
    assert "other_news" in run_cli("shadow").output
    with service.runs.db.read() as conn:
        assert dict(conn.execute("SELECT * FROM lead_shadow_counts")) == {"stop.other_news": 1}
    for fragment in (run, lead, "S1", "S2", "example-private"):
        assert fragment not in json.dumps(info)


@pytest.mark.parametrize("boundary", ["rearm", "stop", "other_news", "restart"])
def test_unanswered_choices_remain_in_the_denominator(cli, monkeypatch, tmp_path, boundary):
    service, fake, _, _ = cli
    lead, run = merged(cli, monkeypatch, in_pane=True)
    assert run_cli("status").exit_code == 0
    assert report()["pending"] == 1
    if boundary == "rearm":
        ok(service.handle("wait", {"first": True, "waiter": "another-arm", "slice": 0}, lead))
    elif boundary == "stop":
        report("stop", run)
    elif boundary == "other_news":
        service.runs.event(run, "blocked", "S2")
        assert run_cli("status").exit_code == 0
    else:
        service, _, _ = build(tmp_path, fake=fake)
        assert not service.shadow.active(run)
    result = service.shadow.report(run)
    assert result["eligible"] == result["no_action"] == 1 and result["pending"] == 0


def test_leads_cannot_opt_in_each_others_run_or_consume_each_others_comparison(cli, monkeypatch):
    service, fake, _, _ = cli
    lead, run = merged(cli, monkeypatch, in_pane=True)
    assert run_cli("status").exit_code == 0
    other, another = launch_and_start(service, fake, steps=("S1",))
    assert run != another
    assert service.handle("shadow", {"action": "stop", "run": run}, other)[0] == 409
    ok(service.handle("cap", {"parallel": 1}, other))
    assert report()["pending"] == 1 and report()["active"]


def test_an_unavailable_shadow_view_does_not_swallow_the_ordinary_wake(cli, monkeypatch):
    service, _, _, _ = cli
    merged(cli, monkeypatch)

    def unavailable(*args):
        raise OSError("unavailable")

    monkeypatch.setattr(service, "_view", unavailable)
    result = run_cli("wait", "--json")
    assert result.exit_code == 0 and json.loads(result.output)["event"]["kind"] == "merged"
    assert report()["recording_errors"] == 1


def test_metrics_failure_never_turns_a_verified_close_into_a_retry(cli, monkeypatch):
    service, _, _, _ = cli
    _, run = merged(cli, monkeypatch, in_pane=True)
    assert run_cli("status").exit_code == 0 and report()["pending"] == 1
    with service.runs.db.write() as conn:
        conn.execute(
            "CREATE TRIGGER no_metrics BEFORE INSERT ON lead_shadow_counts BEGIN SELECT RAISE(ABORT, 'unavailable'); END"
        )
    assert run_cli("close", "S1").exit_code == 0
    assert service.runs.step(run, "S1")["state"] == "closed"
    assert report()["recording_errors"] == 1
    assert "Incomplete counts" in run_cli("shadow").output
