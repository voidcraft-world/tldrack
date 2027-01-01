"""A tell's receipt (lead/tells.py): every tell names a T-id whose stored outcome is what it answered,
delivered, queued or refused, also when a flush, a hook settle or a drop races it; a refused answer
leaves its question open; supersession and a bridge restart keep the record whole."""

import io
import json
import threading
import urllib.error

import pytest
from click.testing import CliRunner

from lead_fakes import CLAUDE_BOX, build, launch_and_start, ok, worker_appears

from tldrack import mission_cli
from tldrack.lead import cli as lead_cli
from tldrack.lead.tells import DELIVERED, KEPT_MAX, QUEUED, REFUSED
from tldrack.pane_typist import STALE_SECONDS, PaneTypist

DRAFT = CLAUDE_BOX.replace("\n❯", "\n❯ the operator is typing", 1)


@pytest.fixture
def rack(tmp_path):
    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1", "S2"))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    service.tick()  # the brief goes
    assert service.typist.pending(worker) == []
    return service, fake, lead, run_id, worker


def receipt(service, lead, tell):
    return ok(service.handle("receipt", {"tell": tell}, lead))["receipt"]


def told(service, lead, body):
    """One tell, and the check every tell owes: a T-id whose stored outcome is the one it answered."""
    status, answer = service.handle("tell", body, lead)
    assert answer["outcome"] in (DELIVERED, QUEUED, REFUSED) and answer["id"].startswith("T-")
    stored = receipt(service, lead, answer["id"])
    assert stored["outcome"] == answer["outcome"] and stored["reason"] == answer.get("reason")
    assert (status < 400) is (answer["outcome"] != REFUSED) is answer["ok"]
    return status, answer


def ask(service, run_id, worker, step="S1"):
    return service.runs.ask(run_id, step, worker, "410 or 404?", blocking=True)["id"]


def state_of(service, qid):
    return service.runs.question(qid)["state"]


# ── the three outcomes ────────────────────────────────────────────────────────


def test_a_typed_tell_answers_delivered_and_keeps_the_fields_a_lead_read_before(rack):
    service, fake, lead, _, worker = rack
    _, body = told(service, lead, {"step": "S1", "text": "use 410"})
    assert body["outcome"] == DELIVERED and body["delivered"] is True and body["queued"] is True
    assert "reason" not in body and "hold" not in body
    assert fake.typed[-1][0] == worker and fake.typed[-1][1].endswith("use 410")
    assert receipt(service, lead, body["id"])["now"] == DELIVERED


def test_a_held_tell_answers_queued_with_why_and_its_receipt_follows_the_line(rack):
    service, fake, lead, _, worker = rack
    fake.panes[worker] = DRAFT
    _, body = told(service, lead, {"step": "S1", "text": "use 410"})
    assert body["outcome"] == QUEUED and body["reason"] == body["hold"] == "a draft is in the input box"
    assert body["delivered"] is False and body["ahead"] == 0
    fake.panes[worker] = CLAUDE_BOX
    service.tick()
    later = receipt(service, lead, body["id"])
    assert later["outcome"] == QUEUED and later["now"] == DELIVERED, "what it answered, and what became of it"
    assert "now delivered" in ok(service.handle("receipt", {"tell": body["id"]}, lead))["text"]


def test_a_tell_behind_an_older_line_says_so(rack):
    service, fake, lead, _, worker = rack
    fake.panes[worker] = DRAFT
    told(service, lead, {"step": "S1", "text": "use 410"})
    _, second = told(service, lead, {"step": "S1", "text": "and say so"})
    assert second["outcome"] == QUEUED and second["ahead"] == 1 and second["reason"]


# ── refused before it was queued ──────────────────────────────────────────────


def test_a_tell_refused_before_its_queue_is_written_down_and_its_question_stays_open(rack):
    service, fake, lead, run_id, worker = rack
    qid = ask(service, run_id, worker)
    fake.drop(worker)
    status, body = told(service, lead, {"step": "S1", "text": "use 410", "question": qid})
    assert status == 409 and body["outcome"] == REFUSED and "no live worker" in body["reason"]
    assert body["queued"] is False and body["delivered"] is False and body["error"]
    assert state_of(service, qid) == "open", "a refused answer never settles its question"
    assert service.typist.pending() == []
    assert receipt(service, lead, body["id"])["question"] == qid


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"step": "S1", "text": "  "}, 400),
        ({"step": "S9", "text": "use 410"}, 404),
        ({"step": "S1", "text": "x", "question": "Q-none"}, 404),
    ],
)
def test_every_refusal_past_the_callers_check_has_a_receipt(rack, body, status):
    service, _, lead, _, worker = rack
    got, answer = told(service, lead, body)
    assert got == status and answer["outcome"] == REFUSED
    assert receipt(service, lead, answer["id"])["step_id"] == body["step"]
    assert service.typist.pending(worker) == []


def test_a_caller_who_leads_nothing_gets_a_plain_refusal_and_writes_nothing(rack):
    service, _, _, _, worker = rack
    status, body = service.handle("tell", {"step": "S1", "text": "use 410"}, worker)
    assert status >= 400 and "id" not in body and "outcome" not in body
    with service.typist.db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM lead_tells").fetchone()[0] == 0


def test_a_second_answer_to_one_question_is_refused_and_the_first_stands(rack):
    service, fake, lead, run_id, worker = rack
    qid = ask(service, run_id, worker)
    _, first = told(service, lead, {"step": "S1", "text": "use 410", "question": qid})
    status, second = told(service, lead, {"step": "S1", "text": "use 404", "question": qid})
    assert first["outcome"] == DELIVERED and status == 409 and second["outcome"] == REFUSED
    assert service.runs.question(qid)["resolution"] == "use 410"
    assert not any("use 404" in text for _, text in fake.typed)


def test_a_question_of_another_run_is_not_this_leads_to_answer(rack):
    service, _, lead, run_id, worker = rack
    with service.runs.db.write() as conn:
        conn.execute(
            "INSERT INTO worker_questions VALUES ('Q-other', 'R-else', 'S1', ?, 'q', 1, NULL, 0, 'open', NULL, NULL, NULL)",
            (worker,),
        )
    status, body = told(service, lead, {"step": "S1", "text": "use 410", "question": "Q-other"})
    assert status == 404 and body["outcome"] == REFUSED and state_of(service, "Q-other") == "open"


# ── races: flush, hook settle, drop, then the lookup ─────────────────────────


def race(service, after_flush):
    """Run `after_flush(rows)` between the tell's flush and its lookup: what a watcher tick, a hook or a
    `lead drop` landing at that moment would do."""
    flush = service.typist.flush

    def raced(rows, cli_of, **more):
        typed = flush(rows, cli_of, **more)
        after_flush(rows)
        return typed

    service.typist.flush = raced


def test_a_line_dropped_between_flush_and_lookup_is_refused_never_delivered(rack):
    """The bug a receipt ends: the line was gone from `pending()`, and gone read as typed."""
    service, fake, lead, run_id, worker = rack
    qid = ask(service, run_id, worker)
    fake.panes[worker] = DRAFT
    race(service, lambda rows: [service.typist.drop(i["id"], "dropped by the lead") for i in service.typist.pending(worker)])
    status, body = told(service, lead, {"step": "S1", "text": "use 410", "question": qid})
    assert status == 409 and body["outcome"] == REFUSED and body["delivered"] is False
    assert "dropped by the lead" in body["reason"]
    assert state_of(service, qid) == "open", "its answer never arrived"
    fake.panes[worker] = CLAUDE_BOX
    service.tick()
    assert not any("use 410" in text for _, text in fake.typed)


def test_a_hook_settling_the_line_before_the_lookup_reads_delivered(rack):
    service, fake, lead, _, worker = rack
    fake.panes[worker] = DRAFT

    def hook(rows):
        (line,) = service.typist.pending(worker)
        assert service.typist.note_prompt(worker, line["text"]) == line["id"]

    race(service, hook)
    _, body = told(service, lead, {"step": "S1", "text": "use 410"})
    assert body["outcome"] == DELIVERED and body["delivered"] is True


def test_a_name_reused_during_the_flush_refuses_the_tell(rack):
    service, fake, lead, run_id, worker = rack
    qid = ask(service, run_id, worker)
    flush = service.typist.flush

    def reused(rows, cli_of, **more):
        rows[worker] = {**rows[worker], "lineage": {"id": "someone-else"}}
        return flush(rows, cli_of, **more)

    service.typist.flush = reused
    status, body = told(service, lead, {"step": "S1", "text": "use 410", "question": qid})
    assert status == 409 and "name reused" in body["reason"] and state_of(service, qid) == "open"
    assert not any("use 410" in text for _, text in fake.typed)


def test_two_answers_to_one_question_at_once_one_is_queued_one_is_refused(rack):
    service, fake, lead, run_id, worker = rack
    qid = ask(service, run_id, worker)
    fake.panes[worker] = DRAFT
    gate = threading.Barrier(2)
    answers: list = []

    def tell(text):
        gate.wait()
        answers.append(told(service, lead, {"step": "S1", "text": text, "question": qid}))

    threads = [threading.Thread(target=tell, args=(text,)) for text in ("use 410", "use 404")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(body["outcome"] for _, body in answers) == [QUEUED, REFUSED]
    (won,) = [body for _, body in answers if body["outcome"] == QUEUED]
    assert service.runs.question(qid)["resolution"] in ("use 410", "use 404")
    assert [item["id"] for item in service.typist.pending(worker)] == [int(won["id"][2:])]


# ── supersession, a later drop, a restart ─────────────────────────────────────


def test_a_superseding_tell_may_answer_the_question_the_one_it_replaces_answered(rack):
    service, fake, lead, run_id, worker = rack
    qid = ask(service, run_id, worker)
    fake.panes[worker] = DRAFT
    _, first = told(service, lead, {"step": "S1", "text": "use 410", "question": qid})
    _, second = told(service, lead, {"step": "S1", "text": "use 404", "question": qid, "supersede": True})
    assert second["outcome"] == QUEUED and second["superseded"] == 1 and second["ahead"] == 0
    old = receipt(service, lead, first["id"])
    assert old["outcome"] == QUEUED and (old["now"], old["dropped"]) == ("dropped", "superseded")
    assert receipt(service, lead, second["id"])["superseded"] == 1
    assert service.runs.question(qid)["resolution"] == "use 404"


def test_a_refused_supersede_changes_nothing(rack):
    service, fake, lead, _, worker = rack
    fake.panes[worker] = DRAFT
    _, first = told(service, lead, {"step": "S1", "text": "use 410"})
    status, body = told(service, lead, {"step": "S1", "text": "use 404", "question": "Q-none", "supersede": True})
    assert status == 404 and body["outcome"] == REFUSED
    assert [f"T-{item['id']}" for item in service.typist.pending(worker)] == [first["id"]], "the earlier tell still waits"


def test_an_answer_taken_back_opens_its_question_again(rack):
    service, fake, lead, run_id, worker = rack
    fake.panes[worker] = DRAFT
    dropped_q = ask(service, run_id, worker)
    _, dropped = told(service, lead, {"step": "S1", "text": "use 410", "question": dropped_q})
    assert ok(service.handle("drop", {"queued": dropped["id"]}, lead))["reopened"] == [dropped_q]
    assert state_of(service, dropped_q) == "open"
    _, again = told(service, lead, {"step": "S1", "text": "use 404, still", "question": dropped_q})
    assert again["outcome"] == QUEUED, "the lead may answer it again"


def test_an_answer_outlives_the_limit_that_drops_a_plain_tell(rack):
    service, fake, lead, run_id, worker = rack
    clear, fake.panes[worker] = fake.panes.get(worker), DRAFT
    _, plain = told(service, lead, {"step": "S1", "text": "by the way"})
    asked = [ask(service, run_id, worker) for _ in range(KEPT_MAX + 1)]
    answers = [told(service, lead, {"step": "S1", "text": f"answer {n}", "question": q})[1] for n, q in enumerate(asked)]
    assert all(one["keep"] for one in answers), "answers count for no KEPT_MAX"
    _, kept = told(service, lead, {"step": "S1", "text": "a review note", "keep": True})
    assert kept["outcome"] == QUEUED, "and take no room from the kept tells"
    service._clock.now += STALE_SECONDS["tell"] + 1
    service.tick()
    assert receipt(service, lead, plain["id"])["dropped"] == "stale"
    assert {receipt(service, lead, one["id"])["now"] for one in answers} == {QUEUED}
    assert {state_of(service, q) for q in asked} == {"resolved"}
    if clear is None:
        del fake.panes[worker]
    else:
        fake.panes[worker] = clear
    for _ in range(len(asked) + 1):
        service.tick()
    assert {receipt(service, lead, one["id"])["now"] for one in answers} == {DELIVERED}


def test_ready_is_refused_once_with_what_the_lead_said_meanwhile(rack):
    service, fake, lead, run_id, worker = rack
    fake.panes[worker] = DRAFT
    qid = service.runs.ask(run_id, "S1", worker, "410 or 404?", blocking=False, assumption="404")["id"]
    _, answer = told(service, lead, {"step": "S1", "text": "use 410", "question": qid})
    ready = {"head": "a" * 40, "title": "Step", "body": "Tested."}
    status, said = service.handle("ready", ready, worker)
    assert status == 409 and said["error"].endswith("use 410") and "`ready` again" in said["error"]
    assert receipt(service, lead, answer["id"])["now"] == QUEUED, "shown in an error is not delivered"
    told(service, lead, {"step": "S1", "text": "and log it"})
    status, said = service.handle("ready", ready, worker)
    assert status == 409 and "and log it" in said["error"] and "use 410" not in said["error"], "only what is new"
    ok(service.handle("ready", ready, worker))


def test_receipts_survive_a_restart_and_ids_are_never_reused(rack):
    service, fake, lead, run_id, worker = rack
    fake.panes[worker] = DRAFT
    _, held = told(service, lead, {"step": "S1", "text": "use 410"})
    fake.drop(worker)
    _, refused = told(service, lead, {"step": "S1", "text": "use 404"})
    worker_row = fake.row(
        worker, service.runs.step(run_id, "S1")["worker_lineage"], parent=service.runs.run(run_id)["lead_identity"]
    )
    fake.panes[worker] = CLAUDE_BOX
    # A new bridge: a fresh typist (nothing in memory) and service on the same file.
    typist = PaneTypist(
        service.typist.db,
        capture=lambda s: fake.panes.get(s),
        clock=service._clock,
        send=lambda s, cli, text: fake.typed.append((s, text)),
    )
    restarted = type(service)(  # the CLI's door, as the fixture's service is: a lead verb carries its key
        runs=service.runs,
        inbox=service.inbox,
        typist=typist,
        gate=service.gate,
        bridge=service.bridge,
        run_root=service.run_root,
        routing_table=dict,
        clock=service._clock,
        keys=service.keys,  # the same rack.sqlite and key directory
    )
    restarted.fake = service.fake
    assert receipt(restarted, lead, refused["id"])["outcome"] == REFUSED
    restarted.tick()
    assert worker_row["live"] and receipt(restarted, lead, held["id"])["now"] == DELIVERED
    _, later = told(restarted, lead, {"step": "S1", "text": "and say so"})
    assert int(later["id"][2:]) > int(refused["id"][2:]) > int(held["id"][2:])


def test_a_receipt_is_this_runs_only(rack):
    service, _, lead, _, _ = rack
    _, body = told(service, lead, {"step": "S1", "text": "use 410"})
    assert service.handle("receipt", {"tell": "T-999999"}, lead)[0] == 404
    assert service.handle("receipt", {"tell": "nope"}, lead)[0] == 400
    assert receipt(service, lead, body["id"])["run"]


# ── the CLI prints the same answer when the tell is refused ──────────────────


def answering(monkeypatch, status: int, body: dict) -> None:
    """The bridge, as `mission_cli.call` meets it: one HTTP answer."""

    def urlopen(request, timeout):
        raise urllib.error.HTTPError(request.full_url, status, "refused", {}, io.BytesIO(json.dumps(body).encode()))

    monkeypatch.setattr(mission_cli.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(lead_cli, "require_session", lambda: "lead-one")


def test_a_refused_tell_prints_its_receipt_and_exits_1(rack, monkeypatch):
    service, fake, lead, _, worker = rack
    fake.drop(worker)
    status, body = service.handle("tell", {"step": "S1", "text": "use 410"}, lead)
    answering(monkeypatch, status, body)
    result = CliRunner().invoke(lead_cli.lead, ["tell", "S1", "use 410"])
    assert result.exit_code == 1
    printed = json.loads(result.stdout)
    assert printed == {key: value for key, value in body.items() if key != "ok"}, "the same answer a tell that went prints"
    assert printed["id"].startswith("T-") and printed["outcome"] == REFUSED and "no live worker" in result.stderr


def test_a_refusal_with_no_receipt_is_only_the_sentence(monkeypatch):
    answering(monkeypatch, 403, {"ok": False, "error": "'x' leads no open run"})
    result = CliRunner().invoke(lead_cli.lead, ["tell", "S1", "use 410"])
    assert result.exit_code == 1 and result.stdout == "" and "leads no open run" in result.stderr


def test_keep_until_delivered_is_sent_only_when_asked(monkeypatch):
    sent: list[dict] = []
    monkeypatch.setattr(lead_cli, "post", lambda verb, body: sent.append(body) or {"ok": True, "id": "T-1", "outcome": QUEUED})
    runner = CliRunner()
    assert runner.invoke(lead_cli.lead, ["tell", "S1", "a note", "--keep-until-delivered"]).exit_code == 0
    assert runner.invoke(lead_cli.lead, ["tell", "S1", "a note"]).exit_code == 0
    assert sent[0]["keep"] is True and "keep" not in sent[1]


# ── beside the wake (lead/service.py § THE WAKE) ──────────────────────────────


def test_tells_and_ticks_at_once_neither_deadlock_nor_starve_the_leads_wake(rack):
    """The tick holds `_typing` around the wake and the flush; a tell holds it around its queue and its
    answer; both take the typist's claim lock inside it. Run both at once: each finishes, every tell
    has its receipt, and the wake reaches the lead while the worker's tells wait behind a draft."""
    service, fake, lead, run_id, worker = rack
    fake.panes[worker] = DRAFT
    service.runs.event(run_id, "blocked", "S1", {"why": "a test"})
    answers: list = []
    errors: list = []

    def tells():
        try:
            for n in range(15):
                answers.append(told(service, lead, {"step": "S1", "text": f"note {n}"}))
        except Exception as err:  # noqa: BLE001 - surfaced by the assert below
            errors.append(err)

    def ticks():
        try:
            for _ in range(15):
                service.tick()
        except Exception as err:  # noqa: BLE001 - surfaced by the assert below
            errors.append(err)

    threads = [threading.Thread(target=tells), threading.Thread(target=ticks)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not any(thread.is_alive() for thread in threads), "deadlocked"
    assert errors == [] and len(answers) == 15
    assert all(body["outcome"] == QUEUED for _, body in answers)
    service.tick()
    assert any(session == lead and "<rack-wake" in text for session, text in fake.typed), "the wake went"
    assert not any("note " in text for _, text in fake.typed), "the tells still wait behind the draft"


# ── review fixes: a 404 that is the route's own, rollback, reopen, a refused tell's traces ──


@pytest.mark.parametrize(
    ("args", "said"),
    [
        (["tell", "S9", "use 410"], "no step S9"),
        (["tell", "S1", "use 410", "--question", "Q-none"], "no question Q-none"),
    ],
)
def test_a_tell_refused_with_a_404_prints_its_receipt_not_restart_advice(rack, monkeypatch, args, said):
    service, _, lead, _, _ = rack
    body = {"step": args[1], "text": args[2], **({"question": args[4]} if len(args) > 3 else {})}
    status, answer = service.handle("tell", body, lead)
    assert status == 404 and answer["outcome"] == REFUSED
    answering(monkeypatch, status, answer)
    result = CliRunner().invoke(lead_cli.lead, args)
    assert result.exit_code == 1 and said in result.stderr and "restart" not in result.stderr
    assert json.loads(result.stdout)["id"] == answer["id"]


def test_a_receipt_the_run_does_not_hold_is_named_not_restart_advice(rack, monkeypatch):
    service, _, lead, _, _ = rack
    answering(monkeypatch, *service.handle("receipt", {"tell": "T-999999"}, lead))
    result = CliRunner().invoke(lead_cli.lead, ["receipt", "T-999999"])
    assert result.exit_code == 1 and "is no tell" in result.stderr and "restart" not in result.stderr


def test_a_bare_404_still_means_the_bridge_predates_the_route(monkeypatch):
    answering(monkeypatch, 404, {"error": "unknown path — POST /lead/status"})
    result = CliRunner().invoke(lead_cli.lead, ["receipt", "T-1"])
    assert result.exit_code == 1 and result.stderr.strip().endswith(lead_cli.MISSING)


def test_an_answer_dropped_without_a_sweep_leaves_its_question_answerable(rack):
    service, fake, lead, run_id, worker = rack
    qid = ask(service, run_id, worker)
    fake.panes[worker] = DRAFT
    _, first = told(service, lead, {"step": "S1", "text": "use 410", "question": qid})
    service.typist.drop(int(first["id"][2:]), "the name reused")  # the typist's own drop: no reopen ran yet
    _, again = told(service, lead, {"step": "S1", "text": "use 404", "question": qid})
    assert again["outcome"] == QUEUED and service.runs.question(qid)["resolution"] == "use 404"


def test_a_refused_supersede_keeps_why_the_earlier_tell_waits(rack):
    service, fake, lead, _, worker = rack
    fake.panes[worker] = DRAFT
    told(service, lead, {"step": "S1", "text": "use 410"})
    assert service.typist.pending(worker)[0]["hold"] == "a draft is in the input box"
    status, _ = told(service, lead, {"step": "S1", "text": "use 404", "question": "Q-none", "supersede": True})
    assert status == 404
    assert service.typist.pending(worker)[0]["hold"] == "a draft is in the input box", "rolled back in memory too"


def test_a_tell_refused_after_its_queue_leaves_no_told_event_and_moves_no_step(rack):
    service, fake, lead, run_id, worker = rack
    service.runs.update_step(run_id, "S1", state="reopened")
    fake.panes[worker] = DRAFT
    race(service, lambda rows: [service.typist.drop(i["id"], "dropped by the lead") for i in service.typist.pending(worker)])
    status, body = told(service, lead, {"step": "S1", "text": "use 410"})
    assert status == 409 and body["outcome"] == REFUSED
    assert service.runs.step(run_id, "S1")["state"] == "reopened"
    told_events = [e for e in service.runs.history(run_id, 200) if e["kind"] == "told"]
    assert all(e["detail"].get("tell") != body["id"] for e in told_events)


# ── the turn a tell started (lead/watcher.py § LIVE CHILDREN) ─────────────────────────────────────────────


def test_next_wake_hands_tell_done_to_a_wait_armed_before_the_tell(tmp_path):
    from lead_fakes import H1
    from tldrack.lead.watcher import IDLE_SETTLE_SECONDS

    service, fake, clock = build(tmp_path)
    lead, run_id = launch_and_start(service, fake, steps=("S1",))
    ok(service.handle("spawn", {"step": "S1"}, lead))
    worker = worker_appears(service, fake, lead, "S1", run_id)
    service.tick()  # the brief goes
    fake.worktree.worker(service.runs.step(run_id, "S1")["branch"]).update(stage="ready", head=H1)
    service.tick()
    assert service.runs.step(run_id, "S1")["state"] == "ready"
    ok(service.handle("status", {}, lead))  # `ready` is heard
    row = next(r for r in fake.rows if r["session"] == worker)
    row["state"] = "free"
    clock.now += 60.0
    service.tick()
    cursor = service.runs.history(run_id, 1)[0]["id"]
    wait = {"waiter": "after-ready", "slice": 0, "after": cursor}
    assert ok(service.handle("wait", {**wait, "first": True}, lead))["event"] is None, "armed, nothing new yet"

    _, answer = told(service, lead, {"step": "S1", "text": "rename the flag"})
    assert answer["outcome"] == DELIVERED
    assert service.runs.next_wake(run_id, cursor) is None, "`told` never wakes the lead that sent it"
    for state, seconds in (("busy", 5.0), ("free", 5.0), ("free", IDLE_SETTLE_SECONDS)):
        row["state"] = state
        clock.now += seconds
        service.tick()
    news = service.runs.next_wake(run_id, cursor)
    assert news is not None and news["kind"] == "tell_done" and news["detail"] == {"tell": answer["id"]}
    wake = ok(service.handle("wait", wait, lead))
    assert wake["event"]["kind"] == "tell_done"
    assert f"S1 finished the turn your tell {answer['id']} started" in wake["text"]
