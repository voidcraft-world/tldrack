"""The review of a chosen step, from the worker's delivery to the LEAD's merge or close (lead/step_review.py).

The policy's harness (`test_lead_review_policy.py`) over a real git repository: the delivered commits, the diffs and the
report are read as the bridge reads them. The reviewer is a script made here, which keeps the packet it was sent. Nothing
here says that a model finds anything.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from lead_fakes import ok, publish
from test_lead_review_policy import PRIVATE, WAIT, H1, S2, Policy
from test_review_evidence import TOKEN, git
from test_reviewer import stream
from tldrack.checklists import ChecklistStore
from tldrack.findings import FindingStore
from tldrack.lead import cli as lead_cli
from tldrack.lead.final_review import FinalReview
from tldrack.lead.merge import MERGE_BUDGET
from tldrack.lead.review_choice import LEAD_REVIEW_WAIT_SECONDS
from tldrack.lead.step_review import Landed, StepReviews, fork_of, review_line
from tldrack.review_evidence import ReviewSources, check_freshness, evidence_digest, run_git, whole_branch
from tldrack.transcript import TranscriptTracker

ASKED = {
    "change": "Keep the label when a session is renamed.",
    "test": "Rename twice and read the label.",
    "done_when": "A renamed session keeps its label.",
}
SAID = {"title": "Keep the label", "body": "The label now follows the session."}

CLIENT = """
here = {here!r}
open(here + "/packets", "a").write(json.dumps(packet) + "\\n")
open(here + "/launches", "a").write(" ".join(sys.argv[1:]).replace("\\n", " ") + "\\n")
deadline = time.monotonic() + 120
while os.path.exists(here + "/hold"):
    if os.getppid() == 1 or time.monotonic() >= deadline:
        sys.exit("review test parent gone or hold expired")
    time.sleep(0.01)
read = [packet["evidence"][0]["id"]]
first = packet["tasks"][0]["id"]
bad = os.path.exists(here + "/finds")
answer = dict(
    coverage=[dict(task=t["id"], verdict="refuted" if bad and t["id"] == first else "held", checked={private!r}, evidence=read)
              for t in packet["tasks"]],
    concerns=[dict(kind="defect", task=first, location={private!r}, description={private!r}, impact={private!r},
                   example={private!r}, evidence=read, next_check={private!r})] if bad else [])
out({printed!r}.replace('"ANSWER"', json.dumps(answer)))
"""


class Steps(Policy):
    """A run whose step 1.2 is chosen, its worker's checkout, and the mode under test plugged in."""

    def __init__(self, tmp_path: Path) -> None:
        self.transcripts = TranscriptTracker()
        super().__init__(tmp_path)
        self.bench.does(CLIENT.format(here=str(tmp_path), private=PRIVATE, printed=stream("ANSWER")))
        self.planned("1.2").update(ASKED)
        self.planned("1.3").update(ASKED)

    def open(self) -> None:
        super().open()
        self.sources = ReviewSources(
            rows=lambda: list(self.fake.rows),
            conversation_of=lambda name: self.fake.conversations.get(name),
            transcripts=self.transcripts,
            checklists=ChecklistStore(self.service.runs.db),
            clock=self.clock,
        )
        self.mode = StepReviews(
            self.service,
            self.sources,
            plan_of=lambda key: self.plan if self.plan and key == self.plan["key"] else None,
            log=self.log.append,
        )
        self.mode.plug()

    def planned(self, step: str) -> dict:
        return next(one for one in self.plan["plan"]["steps"] if one["id"] == step)

    def chosen(self, **choice) -> tuple[str, str]:
        lead, run_id = self.run(**{"steps": ["1.2"], "final": False, **choice})
        ok(self.service.handle("merge-mode", {"lead": lead, "merge": "auto"}, None))
        return lead, run_id

    def spawned(self, lead: str, run_id: str, step: str = "S1", **more) -> str:
        """The step's worker, in a checkout cut from origin/main."""
        worker = self.worker(lead, run_id, step, **more)
        self.fake.conversations[worker] = f"c1c1c1c1-0000-4000-8000-0000000000{step[1:]:0>2}"
        tree = self.tree(run_id, step)
        git(tree, "init", "-q", "-b", "main")
        (tree / "app.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
        git(tree, "add", "-A")
        git(tree, "commit", "-q", "-m", "Start")
        git(tree, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(tree, "checkout", "-q", "-b", "work")
        return worker

    def branch(self, run_id: str, step: str = "S1") -> str:
        return self.service.runs.step(run_id, step)["branch"]

    def tree(self, run_id: str, step: str = "S1") -> Path:
        return Path(self.fake.worktree.trees[self.branch(run_id, step)]["path"])

    def commit(self, run_id: str, name: str = "app.py", text: str = "one\nTWO\nthree\n", step: str = "S1") -> str:
        file = self.tree(run_id, step) / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
        git(self.tree(run_id, step), "add", "-A")
        git(self.tree(run_id, step), "commit", "-q", "-m", "A change")
        return git(self.tree(run_id, step), "rev-parse", "HEAD")

    def ready(self, run_id: str, worker: str, head: str, step: str = "S1") -> None:
        """The worker's own call, then the plugin's push and its open, green pull request."""
        ok(self.service.handle("ready", {"head": head, **SAID}, worker))
        self.pushed(run_id, head, step)

    def pushed(self, run_id: str, head: str, step: str = "S1") -> None:
        publish(self.fake, self.branch(run_id, step), head)
        self.fake.git.head = head
        self.fake.gh.open_pr(self.branch(run_id, step), head)
        self.service.tick()

    def settle(self) -> None:
        for thread in list(self.mode._going.values()):
            thread.join(WAIT)
        assert not self.mode._going

    def sent(self, count: int = 1) -> None:
        ends = time.monotonic() + WAIT
        while len(self.launches) < count:
            assert time.monotonic() < ends, "the reviewer was never started"
            time.sleep(0.01)

    def finds(self) -> None:
        (self.folder / "finds").touch()

    def reviews_of(self, run_id: str) -> list[tuple]:
        """(revision, state, reason), oldest first."""
        view = self.view(run_id)
        return [(one["revision"], one["state"], one.get("reason")) for one in reversed(view["summaries"])]

    @property
    def packets(self) -> list[dict]:
        return [json.loads(line) for line in (self.folder / "packets").read_text().splitlines()]

    def events(self, run_id: str, kind: str = "reviewed") -> list[dict]:
        return [event for event in self.service.runs.history(run_id) if event["kind"] == kind]


@pytest.fixture
def steps(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "config"))
    made = Steps(tmp_path)
    yield made
    made.hold(False)
    made.settle()
    made.reviewer.stop()


@pytest.fixture
def delivered(steps):
    """A chosen change step that was delivered and reviewed: (steps, lead, run id, worker, head)."""
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    head = steps.commit(run_id)
    steps.ready(run_id, worker, head)
    steps.settle()
    return steps, lead, run_id, worker, head


def evidence(packet: dict, kind: str) -> dict[str, str]:
    return {item["label"]: item["text"] for item in packet["evidence"] if item["kind"] == kind}


def left_out(packet: dict) -> set[tuple[str, str, str]]:
    return {(one["kind"], one["label"], one["reason"]) for one in packet["omissions"]}


# ── One review for one delivery ──────────────────────────────────────────────


def test_a_chosen_change_is_reviewed_once_and_then_merged_and_closed(delivered):
    steps, lead, run_id, worker, head = delivered
    assert steps.reviews_of(run_id) == [(head, "finished", None)]
    assert f"review of {head[:10]}: no defect found (/reviews?id=" in ok(steps.service.handle("status", {}, lead))["text"]
    merged = ok(steps.service.handle("merge", {"step": "S1"}, lead))
    assert f"review of {head[:10]}: no defect found" in merged["review"] and merged["review"].endswith("It only advises")
    assert "outside the bridge" not in merged["review"], "the bridge merged it"
    closed = ok(steps.service.handle("close", {"step": "S1"}, lead))
    assert "no defect found" in closed["review"] and steps.fake.killed == [worker]
    steps.settle()
    assert len(steps.launches) == 1 and steps.view(run_id)["calls_used"] == 1 and steps.log == []
    assert steps.events(run_id) == [], "a report that found nothing wakes nobody"


def test_what_the_reviewer_is_sent_is_the_steps_own_delivery(delivered):
    steps, _lead, run_id, worker, head = delivered
    (packet,) = steps.packets
    step = steps.service.runs.step(run_id, "S1")
    assert packet["target"] == {
        "lineage": step["worker_lineage"],
        "conversation": steps.fake.conversations[worker],
        "turn": f"{run_id}.S1",
        "scope": "turn",
        "revision": head,
    }
    assert {task["id"]: task["text"] for task in packet["tasks"]} == {
        "change": ASKED["change"],
        "test": ASKED["test"],
        "done-when": ASKED["done_when"],
    }
    assert list(evidence(packet, "request")) == ["The step's brief"]
    assert "".join(evidence(packet, "reply").values()) == f"{SAID['title']}\n\n{SAID['body']}"
    assert evidence(packet, "change") == {"app.py": "@@ -1,3 +1,3 @@\n one\n-two\n+TWO\n three"}
    assert ("test_result", "A test run of this conversation", "missing") in left_out(packet)


def test_a_report_step_is_reviewed_by_what_the_bridge_saved(steps):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id, kind="report")
    ok(steps.service.handle("report", {"text": "# Found\n\nThe label is kept.\n"}, worker))
    steps.settle()
    digest = f"sha256:{steps.service.runs.step(run_id, 'S1')['report_sha256']}"
    assert steps.reviews_of(run_id) == [(digest, "finished", None)]
    (packet,) = steps.packets
    assert packet["target"]["scope"] == "artifact" and packet["target"]["revision"] == digest
    assert "The label is kept." in evidence(packet, "artifact")["The report"]
    closed = ok(steps.service.handle("close", {"step": "S1"}, lead))
    assert f"review of {digest.removeprefix('sha256:')[:10]}: no defect found" in closed["review"]
    assert len(steps.launches) == 1


def test_a_revised_report_gets_a_review_of_its_own(steps):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id, kind="report")
    for text in ("# One\n", "# Two\n"):
        ok(steps.service.handle("report", {"text": text}, worker))
        steps.settle()
    assert [state for _revision, state, _reason in steps.reviews_of(run_id)] == ["finished", "finished"]
    assert "# Two" in evidence(steps.packets[1], "artifact")["The report"]


def test_the_workers_call_does_not_wait_for_the_review(steps):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    steps.hold()
    head = steps.commit(run_id)
    steps.ready(run_id, worker, head)  # returns while the reviewer is held
    steps.sent()
    assert steps.reviews_of(run_id) == [(head, "pending", None)]
    assert "running: a merge or a close waits for it" in ok(steps.service.handle("status", {}, lead))["text"]


# ── What it says decides nothing ─────────────────────────────────────────────


def test_defects_are_told_and_stop_neither_the_merge_nor_the_close(steps):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    steps.finds()
    head = steps.commit(run_id)
    steps.ready(run_id, worker, head)
    steps.settle()
    (event,) = steps.events(run_id)
    assert event["step_id"] == "S1" and event["detail"]["defects"] == 1 and event["detail"]["revision"] == head
    assert steps.planned("1.2")["state"] == "todo"
    assert ": 1 defect (/reviews?id=" in ok(steps.service.handle("merge", {"step": "S1"}, lead))["review"]
    ok(steps.service.handle("close", {"step": "S1"}, lead))
    assert steps.service.runs.step(run_id, "S1")["state"] == "closed" and len(steps.fake.gh.merges()) == 1


def test_no_word_of_the_review_leaves_its_route(steps):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    steps.finds()
    steps.ready(run_id, worker, steps.commit(run_id))
    steps.settle()
    said = [
        steps.service.handle("merge", {"step": "S1"}, lead),
        steps.service.handle("status", {}, lead),
        steps.service.state_view(),
        steps.service.runs.history(run_id),
        steps.log,
    ]
    assert PRIVATE not in json.dumps(said, default=str)


FAILING = [{"name": "ci-ok", "status": "COMPLETED", "conclusion": "FAILURE"}]


def test_a_clean_report_does_not_pass_a_red_check(delivered):
    steps, lead, run_id, _worker, _head = delivered
    steps.fake.gh.pr["statusCheckRollup"] = FAILING
    status, body = steps.service.handle("merge", {"step": "S1"}, lead)
    assert status == 409 and "review" not in body and steps.fake.gh.merges() == []


@pytest.mark.parametrize("refusal", ["red check", "manual merge", "dirty tree", "busy worker"])
def test_what_would_be_refused_anyway_is_refused_without_a_wait(steps, refusal):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    steps.hold()
    steps.ready(run_id, worker, steps.commit(run_id))
    steps.sent()
    verb = "merge" if refusal in ("red check", "manual merge") else "close"
    if refusal == "red check":
        steps.fake.gh.pr["statusCheckRollup"] = FAILING
    elif refusal == "manual merge":
        ok(steps.service.handle("merge-mode", {"lead": lead, "merge": "manual"}, None))
    elif refusal == "dirty tree":
        steps.fake.git.clean = False
    else:
        next(row for row in steps.fake.rows if row["session"] == worker)["state"] = "busy"
    began = time.monotonic()
    status, _body = steps.service.handle(verb, {"step": "S1"}, lead)
    assert status == 409 and time.monotonic() - began < 10, "the approval's wait is a minute"
    assert steps.fake.gh.merges() == [] and steps.fake.killed == []


# ── The wait ─────────────────────────────────────────────────────────────────


def in_background(call) -> tuple[threading.Thread, list]:
    answers: list = []
    thread = threading.Thread(target=lambda: answers.append(call()), daemon=True)
    thread.start()
    return thread, answers


@pytest.mark.parametrize("verb", ["merge", "close"])
def test_the_lead_waits_for_the_review_and_then_goes_on(steps, verb):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    steps.hold()
    head = steps.commit(run_id)
    steps.ready(run_id, worker, head)
    steps.sent()
    if verb == "close":
        steps.fake.gh.pr["state"] = "MERGED"
    thread, answers = in_background(lambda: steps.service.handle(verb, {"step": "S1"}, lead))
    thread.join(0.5)
    assert thread.is_alive() and steps.fake.gh.merges() == [] and steps.fake.killed == []
    steps.hold(False)
    thread.join(WAIT)
    assert "no defect found" in ok(answers[0])["review"] and len(steps.launches) == 1


def test_a_stalled_review_holds_the_lead_no_longer_than_approved(steps):
    steps.clock = steps.service._clock  # the harness's own; the wait is real seconds
    lead, run_id = steps.chosen(wait_seconds=1)
    worker = steps.spawned(lead, run_id)
    steps.hold()
    steps.ready(run_id, worker, steps.commit(run_id))
    steps.sent()
    began = time.monotonic()
    steps.clock.now += 1
    merged = ok(steps.service.handle("merge", {"step": "S1"}, lead))
    assert time.monotonic() - began < 10
    assert "Incomplete (wait_over, sent)" in merged["review"] and len(steps.fake.gh.merges()) == 1


def test_a_delivery_while_the_lead_waits_is_what_is_merged_and_reviewed(steps):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    steps.hold()
    first = steps.commit(run_id)
    steps.ready(run_id, worker, first)
    steps.sent()
    thread, answers = in_background(lambda: steps.service.handle("merge", {"step": "S1"}, lead))
    thread.join(0.3)
    second = steps.commit(run_id, text="one\n2\nthree\n")
    steps.ready(run_id, worker, second)
    steps.hold(False)
    thread.join(WAIT)
    merged = ok(answers[0])
    assert f"review of {second[:10]}: no defect found" in merged["review"]
    (argv,) = steps.fake.gh.merges()
    assert argv[-1] == second and steps.reviews_of(run_id)[-1] == (second, "finished", None)


@pytest.mark.parametrize("change", ["hold", "red check", "manual merge"])
def test_what_changed_during_the_wait_is_what_decides(steps, change):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    steps.hold()
    steps.ready(run_id, worker, steps.commit(run_id))
    steps.sent()
    thread, answers = in_background(lambda: steps.service.handle("merge", {"step": "S1"}, lead))
    thread.join(0.3)
    if change == "hold":
        ok(steps.service.handle("hold", {"reason": "stop here"}, lead))
    elif change == "red check":
        steps.fake.gh.pr["statusCheckRollup"] = FAILING
    else:
        ok(steps.service.handle("merge-mode", {"lead": lead, "merge": "manual"}, None))
    steps.hold(False)
    thread.join(WAIT)
    assert answers[0][0] == 409 and steps.fake.gh.merges() == []


def test_a_lead_that_lost_its_key_during_the_wait_merges_nothing(steps):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    steps.hold()
    steps.ready(run_id, worker, steps.commit(run_id))
    steps.sent()
    thread, answers = in_background(lambda: steps.service.handle("merge", {"step": "S1"}, lead))
    thread.join(0.3)
    steps.fake.drop(lead)
    other = ok(steps.launch())["session"]
    ok(steps.service.handle("adopt", {"run": run_id}, other))
    steps.hold(False)
    thread.join(WAIT)
    assert answers[0][0] >= 400 and steps.fake.gh.merges() == []


def test_a_merge_and_a_close_at_once_share_one_review_and_close_once(steps):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    steps.hold()
    steps.ready(run_id, worker, steps.commit(run_id))
    steps.sent()
    calls = [
        in_background(lambda verb=verb, more=more: steps.service.handle(verb, {"step": "S1", **more}, lead))
        for verb, more in (("merge", {}), ("close", {"open_pr": True}), ("close", {"open_pr": True}), ("merge", {}))
    ]
    time.sleep(0.3)
    steps.hold(False)
    for thread, _answers in calls:
        thread.join(WAIT)
    closes = [calls[n][1][0][0] for n in (1, 2)]
    assert closes.count(200) == 1 and len(steps.fake.gh.merges()) <= 1 and steps.fake.killed == [worker]
    assert len(steps.launches) == 1 and steps.view(run_id)["calls_used"] == 1


def test_the_cli_waits_for_a_review_too(monkeypatch):
    seen: dict[str, float] = {}

    def post(verb, _body=None, *, timeout=lead_cli.TIMEOUT):
        seen[verb] = timeout
        return {"step": "S1", "pr": 7, "method": "merge", "next": "x", "review": "review of a: none. It only advises"}

    from click.testing import CliRunner

    monkeypatch.setattr(lead_cli, "post", post)
    merged = CliRunner().invoke(lead_cli.lead, ["merge", "S1"])
    assert merged.exit_code == 0 and "It only advises" in merged.output
    CliRunner().invoke(lead_cli.lead, ["close", "S1"])
    assert seen["merge"] > MERGE_BUDGET + LEAD_REVIEW_WAIT_SECONDS and seen["close"] > lead_cli.TIMEOUT + LEAD_REVIEW_WAIT_SECONDS


# ── A new revision, the cap, and what cannot be reviewed ─────────────────────


def test_a_replacement_gets_its_own_review_until_the_calls_are_used(steps):
    lead, run_id = steps.chosen(calls_max=2)
    worker = steps.spawned(lead, run_id)
    heads = []
    for text in ("one\n1\n", "one\n2\n", "one\n3\n"):
        heads.append(steps.commit(run_id, text=text))
        steps.ready(run_id, worker, heads[-1])
        steps.settle()
    assert steps.reviews_of(run_id) == [
        (heads[0], "finished", None),
        (heads[1], "finished", None),
        (heads[2], "skipped", "calls_used"),
    ]
    merged = ok(steps.service.handle("merge", {"step": "S1"}, lead))
    assert f"review of {heads[2][:10]}: not run (calls_used)" in merged["review"] and len(steps.launches) == 2


def test_two_steps_for_one_plan_step_are_ambiguous_and_use_no_call(steps):
    lead, run_id = steps.chosen()
    given = {"id": "S9", "title": "the other half", "brief": "b", "plan_step": "1.2"}
    ok(steps.service.handle("step", {"steps": [given]}, lead))
    worker = steps.spawned(lead, run_id)
    head = steps.commit(run_id)
    steps.ready(run_id, worker, head)
    steps.settle()
    assert steps.reviews_of(run_id) == [(head, "skipped", "ambiguous_step")] and steps.launches == []
    assert "not run (ambiguous_step)" in ok(steps.service.handle("merge", {"step": "S1"}, lead))["review"]


def test_an_abandoned_other_step_leaves_nothing_ambiguous(steps):
    lead, run_id = steps.chosen()
    given = {"id": "S9", "title": "the first try", "brief": "b", "plan_step": "1.2"}
    ok(steps.service.handle("step", {"steps": [given]}, lead))
    ok(steps.service.handle("abandon", {"step": "S9", "reason": "again"}, lead))
    worker = steps.spawned(lead, run_id)
    steps.ready(run_id, worker, steps.commit(run_id))
    steps.settle()
    assert [state for _r, state, _why in steps.reviews_of(run_id)] == ["finished"]


def test_a_title_that_names_another_step_is_ambiguous(steps):
    lead, run_id = steps.chosen()
    given = {"id": "S1", "title": "1.3 · and a bit more", "brief": "b", "plan_step": "1.2"}
    ok(steps.service.handle("step", {"steps": [given]}, lead))
    run, step = steps.service.runs.run(run_id), steps.service.runs.step(run_id, "S1")
    steps.reviews.notify("ready", run, step, H1)
    steps.settle()
    assert steps.reviews_of(run_id) == [(H1, "skipped", "ambiguous_step")] and steps.launches == []


@pytest.mark.parametrize("cause", ["no login", "no conversation", "nothing asked", "no fork"])
def test_a_review_that_cannot_be_had_says_why_and_holds_nobody(steps, cause):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    head = steps.commit(run_id)
    expected = ("incomplete", "evidence_missing")
    if cause == "no login":
        steps.setup = lambda: steps.bench.setup(login=None)
        expected = ("skipped", "no_login")
    elif cause == "no conversation":
        steps.fake.conversations.pop(worker)
    elif cause == "nothing asked":
        for field in ASKED:
            steps.planned("1.2").pop(field)
    else:
        head = "e" * 40  # a commit this checkout does not hold
    steps.ready(run_id, worker, head)
    began = time.monotonic()
    ok(steps.service.handle("merge", {"step": "S1"}, lead))
    assert time.monotonic() - began < 10 and steps.reviews_of(run_id) == [(head, *expected)]
    assert steps.launches == [] and steps.view(run_id)["calls_used"] == 0


def test_a_fault_of_the_mode_stops_nothing_and_is_named_by_kind(steps, monkeypatch):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)

    def broken(*_args, **_more):
        raise RuntimeError(PRIVATE)

    monkeypatch.setattr(steps.mode, "review_step", broken)
    steps.ready(run_id, worker, steps.commit(run_id))
    monkeypatch.setattr(steps.service, "delivered", broken)
    monkeypatch.setattr(steps.service, "_review_line", lambda *_args: None)
    assert "review" not in ok(steps.service.handle("merge", {"step": "S1"}, lead))
    monkeypatch.setattr(steps.service, "_review_line", broken)
    assert "review" not in ok(steps.service.handle("close", {"step": "S1"}, lead))
    steps.settle()
    assert any("RuntimeError" in line for line in steps.log) and PRIVATE not in "".join(steps.log)


# ── A step nobody chose ──────────────────────────────────────────────────────


@pytest.mark.parametrize("approved", [True, False])
def test_a_step_nobody_chose_takes_the_path_it_always_took(steps, monkeypatch, approved):
    if approved:
        lead, run_id = steps.chosen()
    else:
        lead = ok(steps.launch())["session"]
        run_id = steps.start(lead)["run"]
        ok(steps.service.handle("merge-mode", {"lead": lead, "merge": "auto"}, None))
    worker = steps.spawned(lead, run_id, plan_step="1.3" if approved else "1.2")

    def never(*_args, **_more):
        raise AssertionError("the mode was asked about a step nobody chose")

    monkeypatch.setattr(steps.service, "delivered", never)
    monkeypatch.setattr(steps.mode, "_go", never)
    steps.ready(run_id, worker, steps.commit(run_id))
    assert "review of" not in ok(steps.service.handle("status", {}, lead))["text"]
    calls = len(steps.fake.gh.calls)
    assert "review" not in ok(steps.service.handle("merge", {"step": "S1"}, lead))
    views = [argv for argv in steps.fake.gh.calls[calls:] if argv[1:3] == ["pr", "view"]]
    assert len(views) <= 2, "its PR is read no more often than before"
    assert "review" not in ok(steps.service.handle("close", {"step": "S1"}, lead))
    assert steps.launches == [] and steps.rows() == [] and steps.log == []


# ── What the operator sees of a report on earlier work ──


def stale_of(steps, run_id: str) -> dict[str, bool]:
    return {one["revision"]: one.get("stale", False) for one in steps.view(run_id)["summaries"]}


def test_a_report_on_a_replaced_commit_says_so_on_the_card(delivered):
    steps, _lead, run_id, worker, first = delivered
    assert stale_of(steps, run_id) == {first: False}
    second = steps.commit(run_id, text="another\n")
    steps.ready(run_id, worker, second)
    steps.settle()
    assert stale_of(steps, run_id) == {first: True, second: False}


def test_a_report_on_what_was_not_merged_says_so_on_the_card(delivered):
    steps, _lead, run_id, _worker, head = delivered
    group = steps.fake.worktree.worker(steps.branch(run_id))
    group.update(pr_state="merged", pr_head=None)
    assert stale_of(steps, run_id) == {head: False}, "at an unknown commit: not known to have moved"
    group.update(pr_head=head)
    assert stale_of(steps, run_id) == {head: False}
    group.update(pr_head="f" * 40)
    assert stale_of(steps, run_id) == {head: True}


# ── Merged by somebody else, and a restart ───────────────────────────────────


@pytest.mark.parametrize("at", ["the reviewed commit", "another commit"])
def test_a_merge_outside_the_bridge_is_named(delivered, at):
    steps, lead, run_id, _worker, head = delivered
    landed = head if at == "the reviewed commit" else "f" * 40
    group = steps.fake.worktree.worker(steps.branch(run_id))
    group.update(pr_state="merged", pr_head=landed)
    steps.fake.gh.pr.update(state="MERGED", headRefOid=landed)
    text = ok(steps.service.handle("status", {}, lead))["text"]
    assert "its PR was merged outside the bridge" in text
    assert ("which is not what was reviewed" in text) == (at == "another commit")
    assert steps.service.handle("merge", {"step": "S1"}, lead)[1].get("code") != "merging" and steps.fake.gh.merges() == []
    if at == "the reviewed commit":
        assert "merged outside the bridge" in ok(steps.service.handle("close", {"step": "S1"}, lead))["review"]
    assert len(steps.launches) == 1


def test_a_restart_never_sends_a_second_review_of_a_revision(steps):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    head = steps.commit(run_id)
    reserved = steps.reviews.reserve_review(run_id, S2, head)
    assert reserved.new
    steps.restart()
    steps.ready(run_id, worker, head)
    merged = ok(steps.service.handle("merge", {"step": "S1"}, lead))
    assert "Incomplete (interrupted, nothing was sent)" in merged["review"] and steps.launches == []


def test_a_delivery_a_stopped_bridge_never_reviewed_is_reviewed_before_the_merge(steps, monkeypatch):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    head = steps.commit(run_id)
    monkeypatch.setattr(steps.mode, "review_step", lambda _event: None)  # the bridge stopped before the row was made
    steps.ready(run_id, worker, head)
    steps.settle()
    assert steps.reviews_of(run_id) == []
    steps.restart()
    assert "no defect found" in ok(steps.service.handle("merge", {"step": "S1"}, lead))["review"]
    (packet,) = steps.packets
    assert ("reply", "The pull request, as the worker wrote it", "missing") in left_out(packet), (
        "its body is known at ready alone"
    )


# ── The evidence ─────────────────────────────────────────────────────────────


def test_a_secret_and_a_file_that_keeps_them_never_reach_the_packet(steps):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    steps.commit(run_id, ".env", f"KEY={TOKEN}\n")
    head = steps.commit(run_id, "app.py", f"one\nkey = '{TOKEN}'\nthree\n")
    steps.ready(run_id, worker, head)
    steps.settle()
    (packet,) = steps.packets
    assert TOKEN not in json.dumps(packet)
    assert {("change", ".env", "secret"), ("change", "app.py", "secret")} <= left_out(packet)


def test_what_the_worker_merged_in_from_main_is_not_its_change(steps):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    steps.commit(run_id)
    tree = steps.tree(run_id)
    git(tree, "checkout", "-q", "main")
    steps.commit(run_id, "theirs.py", "somebody else\n")
    git(tree, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(tree, "checkout", "-q", "work")
    git(tree, "merge", "-q", "--no-edit", "main")
    steps.ready(run_id, worker, git(tree, "rev-parse", "HEAD"))
    steps.settle()
    assert list(evidence(steps.packets[0], "change")) == ["app.py"]


def test_the_newest_test_run_of_the_conversation_is_evidence(steps, tmp_path):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    transcript = tmp_path / "config" / "projects" / "p" / "c.jsonl"
    transcript.parent.mkdir(parents=True)
    lines = []
    for n, said in enumerate(("1 failed", "7 passed")):
        call = {"type": "tool_use", "id": f"t{n}", "name": "Bash", "input": {"command": "pytest -q"}}
        result = {"type": "tool_result", "tool_use_id": f"t{n}", "content": said}
        lines += [
            {"type": kind, "uuid": f"{kind}{n}", "timestamp": f"2026-12-21T10:0{n}:00Z", "message": {"content": [block]}}
            for kind, block in (("assistant", call), ("user", result))
        ]
    transcript.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    steps.transcripts.update(worker, str(transcript))
    steps.ready(run_id, worker, steps.commit(run_id))
    steps.settle()
    text = evidence(steps.packets[0], "test_result")["pytest -q"]
    assert "7 passed" in text and "1 failed" not in text and "The last of 2 runs of this command in the conversation." in text


def test_a_delivery_too_large_for_one_packet_leaves_its_largest_files_out_by_name(steps):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    for n in range(8):
        name = f"big{n}.py"
        (steps.tree(run_id) / name).write_text("".join(f"line_{n}_{at} = {at}\n" for at in range(4000)), encoding="utf-8")
    head = steps.commit(run_id)
    steps.ready(run_id, worker, head)
    steps.settle()
    (packet,) = steps.packets
    shown, named = evidence(packet, "change"), {label for kind, label, _reason in left_out(packet) if kind == "change"}
    assert "app.py" in shown and named and set(shown) | named == {"app.py", *(f"big{n}.py" for n in range(8))}


def reviewed_packet(steps, lead: str, run_id: str, head: str, worker: str) -> dict:
    steps.ready(run_id, worker, head)
    steps.settle()
    return steps.packets[-1]


STEP_WHOLE = {"over": "step", "complete": True, "whole_work": True}


def test_a_steps_list_is_complete_over_the_step(delivered):
    assert delivered[0].packets[0]["changed_files"] == STEP_WHOLE


def test_a_file_a_step_leaves_out_by_name_hides_nothing(steps):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    steps.commit(run_id, ".env", "KEY=x\n")
    packet = reviewed_packet(steps, lead, run_id, steps.commit(run_id), worker)
    assert ("change", ".env", "secret") in left_out(packet) and packet["changed_files"] == STEP_WHOLE


@pytest.mark.parametrize("why", ["a name with a secret", "too many files"])
def test_a_steps_list_that_hides_a_name_is_not_complete(steps, why):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    names = [f"{TOKEN}.py"] if why == "a name with a secret" else [f"made{n:03}.bin" for n in range(150)]
    for name in names:
        (steps.tree(run_id) / name).write_bytes(b"\0")
    packet = reviewed_packet(steps, lead, run_id, steps.commit(run_id), worker)
    assert packet["changed_files"] == {"over": "step", "complete": False, "whole_work": False}
    assert TOKEN not in json.dumps(packet)


def test_a_report_steps_list_is_never_complete(steps):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id, kind="report")
    ok(steps.service.handle("report", {"text": "# Found\n"}, worker))
    steps.settle()
    assert steps.packets[0]["changed_files"] == {"over": "step", "complete": False, "whole_work": False}


@pytest.mark.parametrize("how", ["merge", "squash"])
def test_a_branch_that_landed_in_part_before_is_not_the_whole_work(steps, how):
    """The changelog went in with the branch's first pull request. The second one's diff lacks it and refutes nothing."""
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    steps.commit(run_id, "CHANGELOG.md", "- The fix\n")
    tree = steps.tree(run_id)
    git(tree, "checkout", "-q", "main")
    git(tree, "merge", "-q", *(["--no-ff", "--no-edit"] if how == "merge" else ["--squash"]), "work")
    if how == "squash":
        git(tree, "commit", "-q", "-m", "squashed")
    git(tree, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(tree, "checkout", "-q", "work")
    if how == "squash":
        git(tree, "merge", "-q", "--no-edit", "main")
    packet = reviewed_packet(steps, lead, run_id, steps.commit(run_id), worker)
    assert list(evidence(packet, "change")) == ["app.py"]
    assert packet["changed_files"] == {"over": "step", "complete": True, "whole_work": False}


def test_a_branch_git_cannot_describe_is_not_known_to_be_whole():
    assert whole_branch(lambda *_args: None, "main", "a" * 40, "b" * 40, ["app.py"]) is False


def test_a_step_after_an_abandoned_try_is_not_the_whole_work(steps):
    lead, run_id = steps.chosen()
    given = {"id": "S9", "title": "the first try", "brief": "b", "plan_step": "1.2"}
    ok(steps.service.handle("step", {"steps": [given]}, lead))
    ok(steps.service.handle("abandon", {"step": "S9", "reason": "again"}, lead))
    worker = steps.spawned(lead, run_id)
    packet = reviewed_packet(steps, lead, run_id, steps.commit(run_id), worker)
    assert packet["changed_files"] == {"over": "step", "complete": True, "whole_work": False}


@pytest.mark.parametrize("how", ["merge", "squash", "fast-forward"])
def test_the_fork_is_found_after_the_branch_landed(tmp_path, how):
    tree = tmp_path / "repo"
    tree.mkdir()
    git(tree, "init", "-q", "-b", "main")

    def commit(name: str) -> str:
        (tree / name).write_text(name, encoding="utf-8")
        git(tree, "add", "-A")
        git(tree, "commit", "-q", "-m", name)
        return git(tree, "rev-parse", "HEAD")

    start = commit("a")
    git(tree, "checkout", "-q", "-b", "work")
    head = commit("b")
    git(tree, "checkout", "-q", "main")
    if how == "merge":
        commit("c")
        git(tree, "merge", "-q", "--no-ff", "--no-edit", "work")
        commit("d")
    elif how == "squash":
        git(tree, "merge", "-q", "--squash", "work")
        git(tree, "commit", "-q", "-m", "squashed")
    else:
        git(tree, "merge", "-q", "--ff-only", "work")
    assert fork_of(run_git, str(tree), "main", head, None if how != "fast-forward" else start) == start
    assert fork_of(run_git, str(tree), "no-such-branch", head, None) is None


# ── The line ─────────────────────────────────────────────────────────────────


def test_a_step_that_moved_on_says_what_was_reviewed():
    said = {
        "target": {"kind": "step", "step": "1.2"},
        "revision": "a" * 40,
        "state": "skipped",
        "reason": "calls_used",
        "at": 1.0,
    }
    assert review_line([], "1.2", None) is None
    assert review_line([], "1.2", "b" * 40) == f"review of {'b' * 10}: none yet"
    assert review_line([said], "1.3", "a" * 40) == f"review of {'a' * 10}: none yet", "another step's is not this one's"
    assert "now stands at bbbbbbbbbb, which has none" in (review_line([said], "1.2", "b" * 40) or "")
    assert "outside" not in (review_line([said], "1.2", "a" * 40, Landed("a" * 40, True)) or "")
    counted = {**said, "state": "incomplete", "reason": "missing_proof", "review": "audit-1", "sent": True}
    counted["counts"] = {"tasks": 3, "unproven": 1, "defects": 2, "missing_proof": 1, "improvements": 1, "omissions": 0}
    line = review_line([counted], "1.2", "a" * 40)
    assert line == f"review of {'a' * 10}: Incomplete, 2 defects, 1 of 3 claims unproven, 1 improvement (/reviews?id=audit-1)"


@pytest.mark.parametrize("kind", ["change", "report"])
def test_the_workers_next_turn_does_not_make_the_report_stale(steps, tmp_path, kind):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id, kind=kind)
    transcript = tmp_path / "config" / "projects" / "p" / f"{steps.fake.conversations[worker]}.jsonl"
    transcript.parent.mkdir(parents=True)
    asked = {"type": "user", "uuid": "u1", "timestamp": "2026-12-21T10:00:00Z", "message": {"content": "Go on"}}
    transcript.write_text(json.dumps(asked) + "\n", encoding="utf-8")
    steps.transcripts.update(worker, str(transcript))
    if kind == "change":
        steps.ready(run_id, worker, steps.commit(run_id))
    else:
        ok(steps.service.handle("report", {"text": "# Found\n"}, worker))
    steps.settle()
    (packet,) = steps.packets
    assert check_freshness(steps.sources, packet["target"], evidence_digest(packet["evidence"]))["state"] == "unknown"


@pytest.mark.parametrize("before", ["a file", "a folder"])
def test_a_folder_in_a_files_place_brings_in_none_of_its_files(steps, before):
    """Git takes `config` for the file and for everything under a folder of that name."""
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    tree = steps.tree(run_id)

    def shape(name: str) -> None:
        if (tree / "config").is_dir():
            (tree / "config" / ".env").unlink()
            (tree / "config").rmdir()
        (tree / "config").unlink(missing_ok=True)
        if name == "a file":
            steps.commit(run_id, "config", "plain\n")
        else:
            steps.commit(run_id, "config/.env", "PLAIN=hidden-words\n")

    shape(before)
    git(tree, "update-ref", "refs/remotes/origin/main", "HEAD")
    shape("a folder" if before == "a file" else "a file")
    steps.ready(run_id, worker, git(tree, "rev-parse", "HEAD"))
    steps.settle()
    (packet,) = steps.packets
    assert "plain" in evidence(packet, "change")["config"] and "hidden-words" not in json.dumps(packet)
    assert ("change", "config/.env", "secret") in left_out(packet)


@pytest.mark.parametrize("verb", ["merge", "close"])
def test_a_lead_that_leads_another_run_after_the_wait_touches_none_of_its_steps(steps, verb):
    """Both runs have an S1. The one that was asked about is the only one the command may be for."""
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    steps.ready(run_id, worker, steps.commit(run_id))
    steps.settle()
    runs, asked = steps.service.runs, []

    def replaced(event) -> None:
        asked.append(event.run["id"])
        run = runs.run(run_id)
        with runs.db.write() as conn:
            conn.execute("UPDATE lead_runs SET state = 'ended' WHERE id = ?", (run_id,))
        other = runs.start(
            lead_identity=run["lead_identity"], lead_session=lead, profile=None, title="Another", plan_path=None,
            plan_text="# plan", run_dir=lambda name: steps.folder / name,
        )  # fmt: skip
        runs.add_step(other["id"], step_id="S1", title="another S1", brief="b", kind="change")

    steps.reviews.plug(before=replaced)
    if verb == "close":
        steps.fake.gh.pr["state"] = "MERGED"
    status, body = steps.service.handle(verb, {"step": "S1"}, lead)
    assert asked == [run_id] and status == 409 and f"not {run_id}" in body["error"]
    assert steps.fake.gh.merges() == [] and steps.fake.killed == []
    assert runs.step(run_id, "S1")["state"] != "closed"


def test_the_final_review_reads_what_the_chosen_steps_review_said(steps):
    """Both modes on one bridge, as main.py builds them."""
    lead, run_id = steps.chosen(final=True)
    worker = steps.spawned(lead, run_id)
    tree = str(steps.tree(run_id))
    final = FinalReview(
        steps.service.runs,
        lambda: steps.reviews,
        steps.reviewer.store,
        FindingStore(steps.service.runs.db),
        plan_of=lambda _key: steps.plan,
        findings_on=lambda: False,
        checkout=lambda _run, _fetch: tree,
        clock=steps.clock,
    )
    steps.reviews.plug(end=final.at_end)
    head = steps.commit(run_id)
    steps.ready(run_id, worker, head)
    ok(steps.service.handle("merge", {"step": "S1"}, lead))
    ok(steps.service.handle("close", {"step": "S1"}, lead))
    ended = ok(steps.service.handle("end", {}, lead))
    assert ended["final_review"]["state"] == "finished" and len(steps.launches) == 2
    assert f"of {head}, before this one." in evidence(steps.packets[1], "artifact")["The review of step S1"]
    assert steps.reviews.view(steps.service.runs.run(run_id))["calls_used"] == 2


# ── For the automatic reviews ────────────────────────────────────────────────


def lineage_of(steps, run_id: str, step: str = "S1") -> str:
    return steps.service.runs.step(run_id, step)["worker_lineage"]


def test_a_chosen_steps_worker_is_covered_by_its_review(steps):
    """Its pull request waits for that one, which is then the review of it (`auto_reviews.py`)."""
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    covers = steps.service.reviews.covers
    lineage = lineage_of(steps, run_id)
    assert covers(lineage) == ("working", 0.0), "it has delivered nothing, however long that takes"
    steps.ready(run_id, worker, steps.commit(run_id))
    steps.settle()
    assert covers(lineage).said == "reviewed"
    assert covers("b0b0b0b0-0000-4000-8000-00000000000b") is None, "nobody of a run"


def test_a_delivered_step_waits_for_its_review_since_the_delivery(steps, monkeypatch):
    lead, run_id = steps.chosen()
    worker = steps.spawned(lead, run_id)
    monkeypatch.setattr(steps.mode, "review_step", lambda _event: None)  # it was lost
    before = steps.clock()
    steps.ready(run_id, worker, steps.commit(run_id))
    steps.settle()
    cover = steps.service.reviews.covers(lineage_of(steps, run_id))
    assert cover.said == "waits" and before <= cover.since <= steps.clock()
    with steps.service.runs.db.write() as conn:
        conn.execute("UPDATE lead_steps SET state = 'reopened' WHERE run_id = ?", (run_id,))
    assert steps.service.reviews.covers(lineage_of(steps, run_id)).said == "working"


def test_a_reserved_review_is_waited_for_since_it_was_reserved(steps):
    lead, run_id = steps.chosen()
    steps.spawned(lead, run_id)
    head = steps.commit(run_id)
    at = steps.clock()
    assert steps.service.reviews.reserve_review(run_id, "step:1.2", head).new
    cover = steps.service.reviews.covers(lineage_of(steps, run_id))
    assert cover.said == "waits" and at <= cover.since <= steps.clock()


def test_a_step_nobody_chose_is_not_covered(steps):
    lead, run_id = steps.chosen(steps=["1.3"])
    steps.spawned(lead, run_id)
    assert steps.service.reviews.covers(lineage_of(steps, run_id)) is None


def test_a_step_that_closed_with_no_review_is_not_waited_for(steps):
    lead, run_id = steps.chosen()
    steps.spawned(lead, run_id)
    lineage = lineage_of(steps, run_id)
    with steps.service.runs.db.write() as conn:
        conn.execute("UPDATE lead_steps SET state = 'closed' WHERE run_id = ?", (run_id,))
    assert steps.service.reviews.covers(lineage) is None


def test_the_worker_of_a_group_is_known_by_its_branch(steps):
    lead, run_id = steps.chosen()
    steps.spawned(lead, run_id)
    group, branch = steps.service.runs.run(run_id)["group_id"], steps.branch(run_id)
    worker_of = steps.service.reviews.worker_of
    assert group and worker_of(group, branch) == lineage_of(steps, run_id)
    assert worker_of(group, "another") is None and worker_of("another", branch) is None
