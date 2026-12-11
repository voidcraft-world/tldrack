"""The overnight run, end to end: plan "Keep a LEAD run moving overnight", step 4.1, its acceptance.

One sealed scenario walks the four outcomes the plan was written for, in the order a night brings them:

1. **The resumed lead wakes.** Its conversation moves to Claude's background host, so its pane is no way in; it
   binds its key with no pane, arms `lead wait`, and hears its workers through the wait alone.
2. **The stalled row pages the operator.** Its harness stops asking; the wake typed into the pane is never
   heard. Past the threshold the row says LEAD STALLED and ONE page leaves through the real notifier and the real
   ntfy sink, retried past an ntfy that answers 503, and the episode ends when the lead hears.
3. **Close waits for merge.** Under AUTO-MERGE a close on the step's open PR is refused and its worker lives;
   after `lead merge` the close passes and the plan ticks with the merge proof.
4. **The worker reads every character.** A 3,000-character review note sent while the worker is busy waits
   (kept past both age limits), outlives a bridge restart, and the worker reads it back byte for byte.

Along the way a worker's question only the operator can answer goes to the inbox, the run's other steps keep
working, the bridge restarts (NEXT, the inbox row's owner and every durable record are checked against the same
rack.sqlite), and the operator answers through the inbox as the route would.

What is real here and what is simulated, which the record the scenario keeps also says (`Record`):

- **simulated**: time (lead_fakes.py `Clock`, ticked by hand), tmux (every pane is lead_fakes.py `TitledLead`,
  driven through the typist's own tmux path), the worktree plugin, git and GitHub (`FakeGh`), and Claude itself
  (the lead's turns are this test calling its verbs with its key, as the CLI would).
- **real on this machine**: the service, its rack.sqlite (re-opened by a second service for the restart), the
  pane typist, the notifier (`NotifyDaemon`) and its ntfy sink (`NtfySink`) POSTing over loopback HTTP to a
  recording ntfy, the note file written and read back from disk, and the 0600 key files.

What this cannot show is a real Claude lead parked in its background host: that spends turns on an account, so it
stays a run by hand; `test_lead_watcher.py § the same wake into a real pane` drives a real tmux pane. The record
never carries a note's or a question's text, nor the ntfy topic.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from lead_fakes import NOTE, CliService, Clock, TitledLead, build, launch_and_start, ok, publish, worker_appears, worker_reads
from test_lead_plan import NOW, TODAY, base
from tldrack import plan_doc
from tldrack.lead import brief, plan_link, stall
from tldrack.lead.service import WAIT_GRACE_SECONDS
from tldrack.lead.tells import DELIVERED, QUEUED
from tldrack.notify import NotifyConfig, NotifyDaemon
from tldrack.pane_typist import FIRST_BRIEF_KIND, PaneTypist

#: An ntfy topic as `tldrack notify --init` makes one: long enough to be its own password.
TOPIC = "tldrack-overnight-abcdefghijklmnop"
QUESTION = "Drop the legacy table now, or keep it one more release?"  # only the operator can say
ANSWER = "keep it one release"


class Ntfy:
    """An ntfy server on loopback that records each publish and answers from `answers`, then 200."""

    def __init__(self) -> None:
        self.posts: list[dict] = []
        self.answers: list[int] = []
        ntfy = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - the stdlib's name
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8")
                status = ntfy.answers.pop(0) if ntfy.answers else 200
                ntfy.posts.append({"path": self.path, "headers": dict(self.headers), "body": body, "status": status})
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def accepted(self) -> list[dict]:
        return [p for p in self.posts if p["status"] == 200]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class Panes:
    """Every pane of the rack, as the typist's own tmux path reaches it: one `TitledLead` per session."""

    def __init__(self) -> None:
        self.tuis: dict[str, TitledLead] = {}
        self.typist: PaneTypist | None = None

    def pane(self, session: str) -> TitledLead:
        tui = self.tuis.get(session)
        if tui is None:
            tui = self.tuis[session] = TitledLead(session)
        tui.note_prompt = self.typist.note_prompt  # the hook reaches the typist the bridge runs now
        return tui

    def run(self, argv: list[str]) -> bool:
        return self.pane(argv[argv.index("-t") + 1].removeprefix("=").removesuffix(":")).run(argv)

    def capture(self, session: str) -> str | None:
        return self.pane(session).capture(session)


class Record:
    """What the night showed, sanitized: pointers, counts and verdicts, each stamped with the minute of simulated
    time it was seen at (`simulated`) or said to be an observation of this machine (`host`)."""

    def __init__(self, clock, start: float) -> None:
        self.clock, self.start = clock, start
        self.simulated: list[dict] = []
        self.host: list[dict] = []

    def saw(self, criterion: str, fact: str) -> None:
        self.simulated.append({"minute": round((self.clock.now - self.start) / 60, 1), "criterion": criterion, "fact": fact})

    def measured(self, criterion: str, fact: str) -> None:
        self.host.append({"criterion": criterion, "fact": fact})

    def text(self) -> str:
        return json.dumps({"simulated time": self.simulated, "host evidence": self.host}, ensure_ascii=False, indent=1)


def boot(tmp_path, clock, ntfy: Ntfy, panes: Panes, fake=None) -> CliService:
    """The bridge as main.py wires it, on the test's rack.sqlite: a page goes through the notifier to ntfy, every
    line through the typist's own tmux path. With `fake`, a restart: the same rack and machine, nothing in memory."""
    service, _, _ = build(tmp_path, clock)
    if fake is not None:
        service.bridge, service.fake = fake.bridge(), fake
    fake = service.fake

    class Config:
        def get(self) -> NotifyConfig:
            return NotifyConfig(topic=TOPIC, server=ntfy.url)

    notifier = NotifyDaemon(config_store=Config(), read_sessions=list, read_presence_count=lambda: 0)
    service.bridge.page = lambda title, body: notifier.send_event(title, body, tags="rotating_light", priority=5)
    service.typist = panes.typist = PaneTypist(
        service.runs.db, capture=panes.capture, run=panes.run, clock=clock, sleep=lambda _s: None
    )
    service.notifier = notifier
    return service


def call(service, verb, payload, key):
    """A lead verb from the background host: its key, no pane, no session (lead/keys.py)."""
    return service.handle(verb, payload, None, key, None)


def tick_for(service, clock, minutes: int) -> None:
    for _ in range(minutes):
        clock.now += 60
        service.tick()


def row(fake, session):
    return next(r for r in fake.rows if r["session"] == session)


def next_verbs(view) -> set[tuple[str, str | None]]:
    return {(a["verb"], a.get("step")) for a in view["next"]}


@pytest.fixture
def ntfy():
    server = Ntfy()
    yield server
    server.close()


def test_the_overnight_run_wakes_pages_waits_for_merge_and_delivers_every_character(tmp_path, ntfy):
    panes = Panes()
    clock = Clock()
    service = boot(tmp_path, clock, ntfy, panes)
    fake = service.fake
    record = Record(clock, clock.now)

    # ── evening: a LEAD under AUTO-MERGE starts three independent steps ─────────────────────────────────────
    lead, run_id = launch_and_start(service, fake, steps=())
    ok(service.handle("merge-mode", {"lead": lead, "merge": "auto"}, None))
    steps = [
        {"id": "S1", "title": "Move parsing", "brief": "b", "plan_step": "2.1"},
        {"id": "S2", "title": "A load timeline", "brief": "b"},
        {"id": "S3", "title": "Retire the legacy table", "brief": "b"},
    ]
    ok(service.handle("step", {"steps": steps}, lead))
    workers = {}
    for sid in ("S1", "S2", "S3"):
        ok(service.handle("spawn", {"step": sid}, lead))
        workers[sid] = worker_appears(service, fake, lead, sid, run_id)
    service.tick()
    for sid, worker in workers.items():
        (brief_line,) = panes.pane(worker).sent
        assert f'step="{sid}"' in brief_line, "each worker took its brief through its own pane"
        assert service.typist.last_line(worker, FIRST_BRIEF_KIND)["receipt"] == "hook", "and its hook proved it"
        row(fake, worker).update(state="busy", prompted=True)  # and started on it
    service.tick()
    ok(service.handle("status", {}, lead))

    # ── 1 · the resumed lead wakes ────────────────────────────────────────────────────────────────────────
    # Claude moves the lead's conversation into its background host: a new conversation, no pane. Its pane stays
    # on the rack and shows the host; keys typed there land on the screen and nothing hears an Enter.
    launch_key = service.key_in(lead)
    parked = fake.park(lead)
    panes.pane(lead).deaf = True
    status, refused = service.handle("status", {}, None, None, None)
    assert status == 403 and refused["code"] == "no_key"
    key = ok(service.handle("bind", {"conversation": parked}, None, None, None))["key"]
    assert service.keys.identity_for(launch_key) is None, "the conversation it left behind lost the key"
    assert ok(call(service, "status", {}, key))["run"] == run_id
    record.saw("1 wakes", "the parked lead bound its key with no pane and read its own run")

    assert ok(call(service, "wait", {"waiter": "harness-one", "slice": 0, "first": True}, key))["event"] is None
    publish(fake, service.runs.step(run_id, "S2")["branch"], ci="pending")  # S2 is ready, its PR waits on CI
    fake.worktree.worker(service.runs.step(run_id, "S2")["branch"]).update(pr_url="https://github.com/o/r/pull/8")
    row(fake, workers["S2"])["state"] = "free"  # `lead ready` ended its turn
    service.tick()
    handed = ok(call(service, "wait", {"waiter": "harness-one", "slice": 0}, key))
    assert handed["event"]["kind"] == "ready" and handed["event"]["step_id"] == "S2", handed
    ok(call(service, "wait", {"ack": handed["cursor"]}, key))
    ok(call(service, "status", {}, key))  # the harness re-invoked the lead: it acts on the wake
    assert service.runs.unwoken(run_id) == [] and panes.pane(lead).keys == [], "heard through the wait; nothing typed"
    record.saw("1 wakes", "a worker's ready reached the parked lead through `lead wait`; the pane was never typed")

    # ── 2 · the harness dies: the pane wake is missed, the row stalls and pages ─────────────────────────────
    # The lead's background wait never re-arms. A worker asks a question only the operator can answer.
    asked = ok(service.handle("ask", {"text": QUESTION, "blocking": True}, workers["S3"]))["question"]
    row(fake, workers["S3"])["state"] = "free"  # it ends its turn to wait for the answer
    service.tick()
    (missed,) = panes.pane(lead).keys
    assert missed.startswith(f'<rack-wake run="{run_id}"') and "S3 asked" in missed and QUESTION not in missed
    assert panes.pane(lead).sent == [], "typed into a pane that shows the host: no Enter was heard"
    record.saw("2 pages", "the pane wake was typed and never heard (the injected miss)")
    tick_for(service, clock, int(service.stall_seconds // 60) - 1)
    assert service.row_fields({"session": lead})["lead"]["stalled"] is None, "under the threshold: quiet"

    ntfy.answers = [503]  # ntfy has a bad minute at the moment the stall opens
    tick_for(service, clock, 1)
    episode = service.row_fields({"session": lead})["lead"]["stalled"]
    assert episode is not None and episode["paged"] == "retrying" and len(ntfy.posts) == 1
    record.saw("2 pages", "LEAD STALLED drawn on the lead's row; the first page was refused by ntfy (503)")
    tick_for(service, clock, int(stall.RETRY_FIRST_SECONDS // 60) + 1)
    (page,) = ntfy.accepted()
    assert service.row_fields({"session": lead})["lead"]["stalled"]["paged"] == "sent"
    assert page["path"] == f"/{TOPIC}" and page["headers"]["Title"] == "LEAD STALLED"
    assert page["headers"]["Priority"] == "5" and page["headers"]["Tags"] == "rotating_light"
    assert lead in page["body"] and QUESTION not in page["body"] and missed not in page["body"], "a pointer only"
    record.measured("2 pages", f"ntfy on loopback took {len(ntfy.posts)} POSTs: one 503, then one 200 titled LEAD STALLED")
    record.saw("2 pages", "the retry after backoff paged the operator once")

    # ── the operator-only question goes to the inbox; the other steps keep working ──────────────────────────
    # The operator's phone points at the lead; the lead's harness comes back and re-arms (the CLI's own re-arm,
    # past the grace the unproved pane line had), hears the question, and escalates it.
    clock.now += WAIT_GRACE_SECONDS
    heard = ok(call(service, "wait", {"waiter": "harness-two", "slice": 0, "first": True}, key))
    assert heard["event"]["kind"] == "asked" and heard["event"]["step_id"] == "S3", heard
    ok(call(service, "wait", {"ack": heard["cursor"]}, key))
    ok(call(service, "status", {}, key))
    tick_for(service, clock, 1)
    assert service.row_fields({"session": lead})["lead"]["stalled"] is None, "the episode ends when the lead hears"
    assert panes.pane(lead).keys == [missed], "the missed line was never typed twice"
    assert service.runs.unwoken(run_id) == []
    record.saw("2 pages", "the re-armed wait handed the question over and the stall closed")

    decision = ok(call(service, "escalate", {"question": asked, "blocking": True}, key))["key"]
    owner = service.inbox.source_of(decision)
    assert owner == {"source": "lead", "run_id": run_id, "state": "open", "steps": ["S3"]}
    assert service.inbox.parked_steps(run_id) == {"S3"}
    assert call(service, "answer", {"key": decision, "kind": "text", "answer": ANSWER}, key)[0] >= 400, "not the lead's"
    publish(fake, service.runs.step(run_id, "S1")["branch"])  # meanwhile S1 is ready with a green PR
    row(fake, workers["S1"])["state"] = "free"
    fake.gh.open_pr(service.runs.step(run_id, "S1")["branch"])
    service.tick()
    view = ok(call(service, "status", {}, key))
    assert ("merge", "S1") in next_verbs(view), view["text"]
    assert not {v for v in next_verbs(view) if v[1] == "S3"}, "S3 waits on the operator; nothing is asked of it"
    record.saw("inbox", "the question went to the inbox as the run's; S3 parked, S1 and S2 kept working")

    # ── 4 · the long note, sent while its worker is busy, waits past both age limits ───────────────────────
    row(fake, workers["S1"])["state"] = "busy"
    told = ok(call(service, "tell", {"step": "S1", "text": NOTE, "from": "review", "keep": True}, key))
    assert told["outcome"] == QUEUED and told["note"]["sha256"]
    tick_for(service, clock, 45)  # a long test run: past the twenty-minute stale limit
    assert panes.pane(workers["S1"]).sent[1:] == [], "nothing is typed into a busy worker"
    assert ok(call(service, "receipt", {"tell": told["id"]}, key))["receipt"]["now"] == QUEUED
    record.saw("4 every character", "a 3,000-character note to a busy worker was queued and kept past 45 minutes")

    # ── the bridge restarts: same rack.sqlite, nothing in memory ────────────────────────────────────────────
    before = next_verbs(ok(call(service, "status", {}, key)))
    service = boot(tmp_path, clock, ntfy, panes, fake)
    view = ok(call(service, "status", {}, key))
    assert view["run"] == run_id, "the lead's key outlived the restart"
    assert next_verbs(view) == before, "NEXT reads the store, not the memory the restart lost"
    assert "PARKED by " + decision in view["text"] and decision in view["text"].split("DECISIONS WAITING ON THE OPERATOR")[1]
    assert service.inbox.source_of(decision) == owner and service.inbox.parked_steps(run_id) == {"S3"}
    assert service.runs.merge_mode(service.runs.run(run_id)["lead_identity"]) == "auto"
    assert ok(call(service, "receipt", {"tell": told["id"]}, key))["receipt"]["now"] == QUEUED, "the note still waits"
    assert service.state_view()["runs"][0]["stalled"] is None, "the closed episode stays closed"
    tick_for(service, clock, 60)
    assert len(ntfy.accepted()) == 1, "no second push after the restart"
    record.saw("restart", "after a restart NEXT, the inbox row's owner, the parked step and the queued note all held")
    record.measured("restart", "a second service on the same rack.sqlite took the key the lead bound before it")

    # ── the operator answers in the inbox; the resumed lead hears it and tells the worker ───────────────────
    service.inbox.answer(decision, "text", ANSWER, via="test inbox")
    answered = ok(call(service, "wait", {"waiter": "harness-three", "slice": 0, "first": True}, key))
    assert answered["event"]["kind"] == "answered" and decision in answered["text"], answered
    assert answered["cursor"] > heard["cursor"], "from the checkpoint the restart kept: nothing handed over twice"
    ok(call(service, "wait", {"ack": answered["cursor"]}, key))
    view = ok(call(service, "status", {}, key))
    assert service.inbox.parked_steps(run_id) == set() and ANSWER in view["text"].split("ANSWERED")[1], view["text"]
    # The lead relays the answer itself: NEXT names no step for it and `--question` refuses an escalated question
    # (an open finding of this run, in its PR), so a plain tell is the way.
    told_s3 = ok(call(service, "tell", {"step": "S3", "text": ANSWER}, key))
    assert told_s3["outcome"] == DELIVERED and panes.pane(workers["S3"]).sent[-1].endswith(ANSWER)
    record.saw("inbox", "the operator's inbox answer woke the lead through its wait, and S3 was told")

    # ── 4 · the worker frees and reads every character ──────────────────────────────────────────────────────
    row(fake, workers["S1"])["state"] = "free"
    service.tick()
    note_line = panes.pane(workers["S1"]).sent[-1]
    assert note_line.startswith(f'<lead-message from="{lead}" run="{run_id}" step="S1" from="review"/> ')
    assert worker_reads(note_line) == NOTE.encode("utf-8"), "the lead's bytes, final line and all"
    receipt = ok(call(service, "receipt", {"tell": told["id"]}, key))["receipt"]
    assert receipt["now"] == DELIVERED and receipt["note"] == brief.note_of(note_line)
    record.measured("4 every character", "the worker's typed line named a file whose 3,000 characters matched")
    record.saw("4 every character", "the kept note reached its worker after the restart, receipt delivered")

    # ── 3 · close waits for merge ───────────────────────────────────────────────────────────────────────────
    plan = base()
    status, refused = call(service, "close", {"step": "S1"}, key)
    assert status == 409 and refused["code"] == "pr_open", refused
    assert workers["S1"] in {r["session"] for r in fake.rows} and fake.killed == [], "the worker lives"
    (run,) = service.state_view()["runs"]
    assert plan_link.reconcile(plan, run["steps"], now=NOW, today=TODAY)[-1].startswith("plan: 2.1 doing")
    record.saw("3 close waits", "a close on S1's open PR was refused under AUTO-MERGE; its worker lived")

    merged = ok(call(service, "merge", {"step": "S1"}, key))
    assert merged["ok"] and len(fake.gh.merges()) == 1 and fake.gh.pr["state"] == "MERGED"
    closed = ok(call(service, "close", {"step": "S1"}, key))
    assert closed["merged"] is True and fake.killed == [workers["S1"]]
    (run,) = service.state_view()["runs"]
    (s1,) = [s for s in run["steps"] if s["step_id"] == "S1"]
    assert s1["merge_proof"]["pr"] == 7 and s1["merge_proof"]["head"] == fake.gh.pr["headRefOid"]
    assert plan_link.reconcile(plan, run["steps"], now=NOW, today=TODAY) == ["plan: 2.1 done · https://github.com/o/r/pull/7"]
    assert plan_doc.step_of(plan, "2.1")["state"] == "done"
    record.saw("3 close waits", "after `lead merge` the close passed and the plan ticked on the stored merge proof")

    # ── the morning: one page all night, and a record that carries no payload ────────────────────────────────
    assert len(ntfy.accepted()) == 1
    text = record.text()
    for secret in (TOPIC, QUESTION, ANSWER, NOTE[:40], NOTE[-40:]):
        assert secret not in text, f"the record is sanitized: {secret[:20]}…"
    assert {e["criterion"] for e in record.simulated} >= {"1 wakes", "2 pages", "3 close waits", "4 every character"}
    print(text)  # the record: `pytest -s` shows it, and a failure shows it up to the failing step
