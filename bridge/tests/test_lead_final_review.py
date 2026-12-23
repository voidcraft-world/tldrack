"""The final review of a LEAD run: what it says was merged, delivered and missing, and that it never decides the end.

The LEAD service, the review service and the stores are the real ones over fakes, as in `test_lead_review_policy.py`. The
repository is a real one, made here. The reviewer is a script that keeps what it was sent: no model, no login, no other host.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

import pytest

from lead_fakes import ok
from test_lead_review_policy import CHOICE, Policy
from test_memory_routes import build_rack
from test_review_evidence import TOKEN, git
from test_reviewer import stream
from tldrack.findings import FindingEvidence, FindingObserver, FindingProducer, FindingStore, FindingSubmission
from tldrack.lead import cli as lead_cli
from tldrack.lead import final_review
from tldrack.lead.final_review import FinalReview, _fold, _Piece, _shares
from tldrack.lead.review_choice import LEAD_REVIEW_WAIT_SECONDS
from tldrack.lead.reviews import ReviewCallbacks, step_target
from tldrack.plan_doc import mark_done
from tldrack.review_evidence import _Part, packet_issue
from tldrack.review_store import ReportEnd

FINAL_TARGET = {"lineage": "a" * 8, "conversation": "c", "turn": "t", "scope": "turn", "revision": "sha256:" + "0" * 64}
ONLY_FINAL = {"steps": [], "final": True, "calls_max": 1, "wait_seconds": 30}
WORKERS = {name: f"0{n}0{n}0{n}0{n}-0000-4000-8000-00000000000{n}" for n, name in enumerate(("S1", "S2", "S3", "S4"), 1)}
USAGE = {
    "model": "claude-opus-5-6",
    "input_tokens": 1,
    "output_tokens": 1,
    "turns": 1,
    "duration_ms": 1,
    "list_usd": 0.1,
    "plan": None,
}

CLIENT = """
here = {here!r}
json.dump(packet, open(here + "/packet.part", "w"))
os.replace(here + "/packet.part", here + "/packet.json")
open(here + "/launches", "a").write("sent\\n")
while os.path.exists(here + "/hold"):
    time.sleep(0.01)
read = [packet["evidence"][0]["id"]]
bad = {refuted!r}
answer = dict(
    coverage=[dict(task=t["id"], verdict="refuted" if t["id"] == bad else "held", checked="Read.", evidence=read)
              for t in packet["tasks"]],
    concerns=[dict(kind="defect", task=bad, location="app.py", description="It is not what was asked.", impact="Wrong.",
                   example="One case.", evidence=read, next_check="Look again.")] if bad else [])
out({printed!r}.replace('"ANSWER"', json.dumps(answer)))
"""


class World(Policy):
    """A run's repository beside the policy's bridge. `main` is what `origin/main` was fetched as."""

    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path / "repo"
        self.root.mkdir()
        git(self.root, "init", "-q", "-b", "main")
        self.findings_on = False
        self.commit("main", {"app.py": "one\ntwo\nthree\n", "other.py": "other\n"})
        self.fetched: list[bool] = []
        super().__init__(tmp_path)
        self.answers()

    def open(self) -> None:
        super().open()
        self.findings = FindingStore(self.service.runs.db)
        self.reviewer._findings_on = lambda: self.findings_on
        final = FinalReview(
            self.service.runs,
            lambda: self.reviews,
            self.reviewer.store,
            self.findings,
            plan_of=lambda key: self.plan if self.plan and key == self.plan["key"] else None,
            findings_on=lambda: self.findings_on,
            checkout=lambda _run, fetch: (self.fetched.append(fetch), str(self.root))[1],
            clock=self.clock,
        )
        self.reviews._callbacks = ReviewCallbacks(end=final.at_end)

    def answers(self, refuted: str | None = None) -> None:
        self.bench.does(CLIENT.format(here=str(self.folder), refuted=refuted, printed=stream("ANSWER")))

    # ── The repository ──

    def commit(self, branch: str, files: dict[str, str | None]) -> str:
        if branch != "main":
            git(self.root, "checkout", "-q", "-B", branch, "main")
        for path, text in files.items():
            place = self.root / path
            if text is None:
                place.unlink()
                if place.parent != self.root and not any(place.parent.iterdir()):
                    place.parent.rmdir()
                continue
            place.parent.mkdir(parents=True, exist_ok=True)
            place.write_text(text)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", branch)
        head = git(self.root, "rev-parse", "HEAD")
        git(self.root, "checkout", "-q", "main")
        self.push()
        return head

    def push(self) -> None:
        git(self.root, "update-ref", "refs/remotes/origin/main", "main")

    def land(self, head: str, how: str = "squash") -> str:
        if how == "squash":
            git(self.root, "merge", "-q", "--squash", head)
            git(self.root, "commit", "-q", "-m", "squashed")
        elif how == "merge":
            git(self.root, "merge", "-q", "--no-ff", "-m", "merged", head)
        else:
            fork = git(self.root, "merge-base", "main", head)
            git(self.root, "cherry-pick", f"{fork}..{head}")
        self.push()
        return git(self.root, "rev-parse", "main")

    # ── The run ──

    def step(self, lead: str, step: str, plan_step: str | None, kind: str = "change", **more) -> None:
        given = {"id": step, "title": f"Run step {step}", "brief": "b", "kind": kind, **more}
        ok(self.service.handle("step", {"steps": [{**given, **({"plan_step": plan_step} if plan_step else {})}]}, lead))

    def close(self, run_id: str, step: str, **fields) -> None:
        self.service.runs.update_step(run_id, step, state="closed", worker_lineage=WORKERS[step], **fields)

    def merged(self, run_id: str, step: str, head: str, commit: str | None) -> None:
        proof = {"pr": 7, "url": f"https://github.com/o/r/pull/{step[1:]}", "head": head, "commit": commit, "at": 1.0}
        self.close(run_id, step, close_facts={"claim": head}, merged=proof)

    def mixed(self, **choice) -> tuple[str, str]:
        """1.2 merged, 1.3 delivered with its pull request open, 1.5 given up."""
        lead, run_id = self.run(**{**ONLY_FINAL, **choice})
        for step, plan_step in (("S1", "1.2"), ("S2", "1.3"), ("S3", "1.5")):
            self.step(lead, step, plan_step)
        self.first = self.commit("b1", {"app.py": "one\nTWO\nthree\n", "tests/test_app.py": "assert TWO\n"})
        self.landed = self.land(self.first)
        self.second = self.commit("b2", {"late.py": "late\n"})
        self.merged(run_id, "S1", self.first, self.landed)
        self.close(run_id, "S2", close_facts={"claim": self.second, "pr": "https://github.com/o/r/pull/2"})
        ok(self.service.handle("abandon", {"step": "S3", "reason": "no time"}, lead))
        return lead, run_id

    def end(self, lead: str) -> tuple[int, dict]:
        return self.service.handle("end", {"report": "done"}, lead)

    def end_beside(self, lead: str) -> tuple[threading.Thread, list]:
        """An end that waits for its reviewer, which has the packet by now."""
        said: list = []
        key = self.service.key_in(lead)
        thread = threading.Thread(target=lambda: said.append(self.service.handle("end", {}, lead, key)))
        thread.start()
        until = time.monotonic() + 20
        while not self.launches and time.monotonic() < until:
            time.sleep(0.01)
        assert self.launches
        return thread, said

    # ── What came of it ──

    @property
    def packet(self) -> dict:
        return json.loads((self.folder / "packet.json").read_text())

    def evidence_of(self, label: str) -> str:
        (item,) = [item for item in self.packet["evidence"] if item["label"].startswith(label)]
        return item["text"]

    def lines(self) -> dict[str, str]:
        return {task["id"]: task["text"] for task in self.packet["tasks"]}

    def left_out(self) -> list[str]:
        return [f"{left['label']} ({left['reason']})" for left in self.packet["omissions"]]

    def final(self, run_id: str) -> list[dict]:
        view = self.reviews.view(self.service.runs.run(run_id))
        return [said for said in view["summaries"] if said["target"]["kind"] == "final"]

    def state(self, run_id: str) -> str:
        return self.service.runs.run(run_id)["state"]

    def reviewed(self, step: str, revision: str, scope: str = "commit") -> str:
        """A report on one step's work, as a press or a chosen step leaves it."""
        store = self.reviewer.store
        target = {
            "lineage": WORKERS[step],
            "conversation": "c1",
            "turn": f"t-{revision[-6:]}",
            "scope": scope,
            "revision": revision,
        }
        audit = store.reserve(target, label="wt", model="opus").review.id
        store.pin(audit, "sha256:" + "e" * 64)
        store.send(audit)
        item = {"id": "e1", "kind": "change", "label": "a file", "digest": "sha256:" + "f" * 64, "excerpt": None}
        said = {"task": "t1", "verdict": "held", "checked": f"checked {step}", "evidence": ["e1"]}
        report = {
            "target": target,
            "tasks": [{"id": "t1", "text": f"the claim of {step}", "source": "e1"}],
            "omissions": [],
            "evidence": [item],
            "coverage": [said],
            "concerns": [],
        }
        counts = {"tasks": 1, "unproven": 0, "defects": 0, "missing_proof": 0, "improvements": 0, "omissions": 0}
        store.finish(audit, ReportEnd(report, counts, USAGE))
        return audit


@pytest.fixture
def world(tmp_path):
    made = World(tmp_path)
    yield made
    made.hold(False)
    made.reviewer.stop()


# ── What it says ─────────────────────────────────────────────────────────────


def test_the_report_tells_merged_delivered_and_missing_work_apart(world):
    lead, run_id = world.mixed()
    body = ok(world.end(lead))
    assert body["state"] == "ended" and body["final_review"]["state"] == "finished" and "only advises" in body["note"]
    assert packet_issue(world.packet) is None
    lines = world.lines()
    assert lines["step-1-2"] == "1.2 [merged] Invented step 1.2"
    assert lines["step-1-3"] == "1.3 [delivered, not merged] Invented step 1.3"
    assert lines["step-1-5"] == "1.5 [missing] Invented step 1.5"
    assert set(lines) == {"combined", "scope", "step-1-2", "step-1-3", "step-1-5"}, "1.1 was done before and 1.4 is dropped"
    stored = world.reviewer.store.detail(body["final_review"]["review"]).report
    assert [task["text"] for task in stored["tasks"]] == list(lines.values()), "the report says it, whatever the verdicts are"
    record = world.evidence_of("The run's record")
    for said in (
        f"Merged: 1\n- 1.2 Invented step 1.2: S1 (commit {world.first}, landed as {world.landed}",
        f"(main does not have it): 1\n- 1.3 Invented step 1.3: S2 (commit {world.second}",
        "Missing: 1\n- 1.5 Invented step 1.5: S3 (abandoned: no time)",
        "- 1.1 Invented step 1.1: done outside this run\n- 1.4 Invented step 1.4: dropped from the plan",
    ):
        assert said in record
    assert "-two\n+TWO" in world.evidence_of("The change of step 1.2") and "+late" in world.evidence_of("The change of step 1.3")
    assert "assert TWO" in world.evidence_of("The tests of step 1.2")
    assert any("test runs" in left for left in world.left_out()), "nobody kept what the tests printed"
    target = world.packet["target"]
    assert target["lineage"] == world.service.runs.run(run_id)["lead_identity"]
    assert target["revision"] == body["final_review"]["revision"]


@pytest.mark.parametrize("claim", ["step-1-2", "combined", "scope"])
def test_a_verdict_changes_no_merge_no_close_and_not_the_end(world, claim):
    lead, run_id = world.mixed()
    before = world.service.runs.steps(run_id)
    world.answers(refuted=claim)
    body = ok(world.end(lead))
    assert body["state"] == "ended" and body["final_review"]["counts"]["defects"] == 1 and "1 defects" in body["note"]
    assert world.service.runs.steps(run_id) == before and world.fake.gh.merges() == []


@pytest.mark.parametrize("how", ["squash", "merge", "rebase"])
def test_a_steps_change_is_its_own_however_it_was_merged(world, how):
    lead, run_id = world.run(**ONLY_FINAL)
    world.step(lead, "S1", "1.2")
    git(world.root, "checkout", "-q", "-b", "b1")
    for text in ("one\ntwo\nthree\nfour\n", "one\ntwo\nthree\nfour\nfive\n"):
        (world.root / "app.py").write_text(text)
        git(world.root, "commit", "-qam", "work")
    head = git(world.root, "rev-parse", "HEAD")
    git(world.root, "checkout", "-q", "main")
    world.commit("main", {"other.py": "somebody else\n"})
    world.merged(run_id, "S1", head, world.land(head, how))
    ok(world.end(lead))
    change = world.evidence_of("The change of step 1.2")
    assert "+four\n+five" in change and "somebody else" not in change


def test_what_later_work_did_to_a_merged_step_is_shown(world):
    lead, run_id = world.run(**ONLY_FINAL)
    world.step(lead, "S1", "1.2")
    world.step(lead, "S2", "1.3")
    first = world.commit("b1", {"app.py": "one\nTWO\nthree\n"})
    world.merged(run_id, "S1", first, world.land(first))
    second = world.commit("b2", {"app.py": "one\ntwo\nthree\n"})
    world.merged(run_id, "S2", second, world.land(second))
    ok(world.end(lead))
    assert "- S1: app.py" in world.evidence_of("The run's record")
    assert "since step S1 landed" in (after := world.evidence_of("What main changed")) and "-TWO\n+two" in after


def test_a_run_with_a_boundary_owes_only_what_is_inside_it(world):
    lead = ok(world.launch(reviews={**CHOICE, **ONLY_FINAL}))["session"]
    run_id = world.start(lead, through_wave=2)["run"]
    world.step(lead, "S1", "1.2")
    world.step(lead, "S4", None, outside_plan="a broken build")
    first = world.commit("b1", {"app.py": "1\n"})
    world.merged(run_id, "S1", first, world.land(first))
    fix = world.commit("b4", {"build.py": "1\n"})
    world.merged(run_id, "S4", fix, world.land(fix))
    ok(world.end(lead))
    lines = world.lines()
    assert lines["step-1-3"].startswith("1.3 [missing]") and "step-1-5" not in lines
    assert lines["run-s4"] == "S4 [merged, no step of the plan] Run step S4"
    record = world.evidence_of("The run's record")
    assert "boundary: 1\n- S4 Run step S4: a broken build" in record
    assert "- 1.5 Invented step 1.5: past the operator's boundary" in record
    assert "through wave 2" in world.evidence_of("The plan, and what the operator authorized")


def test_a_run_of_reports_is_held_to_its_reports(world):
    lead, run_id = world.run(**ONLY_FINAL)
    for step, plan_step in (("S1", "1.2"), ("S2", "1.3")):
        world.step(lead, step, plan_step, kind="report")
        text = f"# What {step} found\n"
        path = world.folder / f"{step}.md"
        path.write_text(text)
        world.close(run_id, step, report_path=str(path), report_sha256=hashlib.sha256(text.encode()).hexdigest())
    (world.folder / "S2.md").write_text("written over\n")
    ok(world.end(lead))
    lines = world.lines()
    assert lines["step-1-2"].startswith("1.2 [reported]") and "combined" not in lines
    assert world.evidence_of("The report of step S1") == "# What S1 found\n"
    assert "The report of step S2 (unreadable)" in world.left_out() and "written over" not in json.dumps(world.packet)


def test_nothing_that_keeps_or_looks_like_a_secret_is_sent(world):
    lead, run_id = world.run(**ONLY_FINAL)
    world.step(lead, "S1", "1.2")
    first = world.commit("b1", {"app.py": f'call("{TOKEN}")\n', ".env": "PLAIN=hidden-words\n"})
    world.merged(run_id, "S1", first, world.land(first))
    ok(world.end(lead))
    sent = json.dumps(world.packet)
    assert TOKEN not in sent and "hidden-words" not in sent and 'call(\\"' in sent
    assert {"app.py, step S1 (secret)", ".env, step S1 (secret)"} <= set(world.left_out())


def test_a_file_named_like_a_pattern_brings_in_no_other(world):
    lead, run_id = world.run(**ONLY_FINAL)
    world.step(lead, "S1", "1.2")
    first = world.commit("b1", {"*": "a star\n", ".env": "PLAIN=hidden-words\n"})
    world.merged(run_id, "S1", first, world.land(first))
    ok(world.end(lead))
    assert "+a star" in world.evidence_of("The change of step 1.2") and "hidden-words" not in json.dumps(world.packet)


@pytest.mark.parametrize("before", [True, False])
def test_a_folder_in_a_files_place_brings_in_none_of_its_files(world, before):
    """Git takes `config` for the file and for everything under a folder of that name."""
    shapes = [{"config": "plain\n"}, {"config": None, "config/.env": "PLAIN=hidden-words\n", "config/a.py": "shown\n"}]
    if not before:
        shapes = [{"config/.env": "PLAIN=hidden-words\n"}, {"config/.env": None, "config": "plain\n"}]
    lead, run_id = world.run(**ONLY_FINAL)
    world.step(lead, "S1", "1.2")
    world.commit("main", shapes[0])
    first = world.commit("b1", shapes[1])
    world.merged(run_id, "S1", first, world.land(first))
    ok(world.end(lead))
    change = world.evidence_of("The change of step 1.2")
    assert "=== config\n" in change and "plain" in change and "hidden-words" not in json.dumps(world.packet)
    assert "config/.env, step S1 (secret)" in world.left_out()


def test_a_large_run_fits_and_says_what_was_cut(world):
    lead, run_id = world.run(**ONLY_FINAL)
    steps = [f"S{n}" for n in range(1, 41)]
    given = [{"id": step, "title": f"Run step {step}", "brief": "b"} for step in steps]
    ok(world.service.handle("step", {"steps": given}, lead))
    big = "".join(f'"line {n}"\n' for n in range(1500))
    for step in steps:
        head = world.commit("b", {f"{step}.py": big, f"tests/test_{step}.py": big})
        world.service.runs.update_step(run_id, step, state="closed", close_facts={"claim": head})
    body = ok(world.end(lead))
    packet = world.packet
    assert body["final_review"]["state"] == "finished" and packet_issue(packet) is None
    changes = [item for item in packet["evidence"] if item["kind"] == "change"]
    assert len(changes) == 40 and all(item["text"].count("=== ") == 2 for item in changes), "every file of every step is there"
    assert "The change of step S9 (delivered, not merged) (truncated)" in world.left_out()


def one_step(world, files: dict, *, elsewhere: bool = False) -> dict:
    """What the list of a run with one merged step is worth. The invented plan has a step done before the run."""
    if not elsewhere:
        world.plan["plan"]["steps"] = [step for step in world.plan["plan"]["steps"] if step["state"] != "done"]
    lead, run_id = world.run(**ONLY_FINAL)
    world.step(lead, "S1", "1.2")
    head = world.commit("b1", files)
    world.merged(run_id, "S1", head, world.land(head))
    ok(world.end(lead))
    return world.packet["changed_files"]


RUN_WHOLE = {"over": "run", "complete": True, "whole_work": True}
RUN_PART = {"over": "run", "complete": True, "whole_work": False}
RUN_NOT_SURE = {"over": "run", "complete": False, "whole_work": False}


def test_a_runs_list_is_complete_over_the_run(world):
    assert one_step(world, {"app.py": "1\n", "tests/test_app.py": "assert 1\n", ".env": "K=x\n"}) == RUN_WHOLE
    assert ".env, step S1 (secret)" in world.left_out(), "named, so not hidden"


def test_a_run_with_work_done_elsewhere_is_not_the_whole_work(world):
    assert one_step(world, {"app.py": "1\n"}, elsewhere=True) == RUN_PART


def test_a_run_with_a_step_that_was_given_up_is_not_the_whole_work(world):
    world.plan["plan"]["steps"] = [step for step in world.plan["plan"]["steps"] if step["state"] != "done"]
    lead, _run_id = world.mixed()
    ok(world.end(lead))
    assert world.packet["changed_files"] == RUN_PART


def test_a_run_that_hides_a_name_is_not_complete(world):
    assert one_step(world, {"app.py": "1\n", f"{TOKEN}.py": "1\n"}) == RUN_NOT_SURE
    assert TOKEN not in json.dumps(world.packet)


def test_a_run_whose_step_cannot_be_read_is_not_complete(world):
    world.plan["plan"]["steps"] = [step for step in world.plan["plan"]["steps"] if step["state"] != "done"]
    lead, run_id = world.run(**ONLY_FINAL)
    for step, plan_step in (("S1", "1.2"), ("S2", "1.3")):
        world.step(lead, step, plan_step)
    head = world.commit("b1", {"app.py": "1\n"})
    world.merged(run_id, "S1", head, world.land(head))
    world.merged(run_id, "S2", "d" * 40, None)
    ok(world.end(lead))
    assert any(left.startswith("What step 1.3") for left in world.left_out())
    assert world.packet["changed_files"] == RUN_NOT_SURE


def test_a_change_past_the_most_items_is_not_hidden_silently(world, monkeypatch):
    monkeypatch.setattr(final_review, "REVIEW_EVIDENCE_MAX", 3)
    assert one_step(world, {"app.py": "1\n"}) == RUN_NOT_SURE
    assert "The change of step 1.2 (merged) (too_large)" in world.left_out()


def test_a_section_with_no_room_takes_its_name_with_it(world):
    piece = _Piece("change", "The change", tuple((f"=== made{n:04}.py", "x" * 400) for n in range(4000)), {})
    packet, _provenance = final_review._packed(FINAL_TARGET, [], [piece], _Part(), whole=True)
    assert "=== made3999.py" not in packet["evidence"][0]["text"]
    assert packet["changed_files"] == RUN_NOT_SURE


# ── What other reviews and findings say ──────────────────────────────────────


def test_step_reviews_are_used_when_they_read_what_was_delivered(world):
    lead, run_id = world.mixed(steps=["1.2", "1.3", "1.5"], calls_max=5)
    audit = world.reviewed("S1", world.first)
    world.reviewed("S2", "ab" * 20)
    ok(world.end(lead))
    used = world.evidence_of("The review of step S1")
    assert "the claim of S1: held. checked S1" in used and world.first in used and audit
    left = world.left_out()
    assert "The review of step S2: stale, it read abababababab and not what was delivered (missing)" in left
    assert "checked S2" not in json.dumps(world.packet) and len(world.launches) == 1


def test_a_chosen_step_with_no_report_is_named(world):
    lead, run_id = world.mixed(steps=["1.2"], calls_max=2)
    world.reviews.skip_review(run_id, step_target("1.2"), world.first, "ambiguous_step")
    ok(world.end(lead))
    assert "The review of step S1: it was chosen, and none has a report (missing)" in world.left_out()


def test_open_findings_are_read_only_with_the_switch_on_and_its_own_make_nothing_stale(world):
    lead, run_id = world.mixed()

    def report(text: str) -> None:
        submission = FindingSubmission("submission-1", text, "It breaks.", (FindingEvidence("seen"),), "Look.")
        who = FindingObserver("agent", WORKERS["S1"], "worker")
        world.findings.capture(submission, FindingProducer(who, source_lineage=WORKERS["S1"], source_label="worker"))

    report("The label is lost.")
    world.findings_on = True
    world.answers(refuted="combined")
    body = ok(world.end(lead))
    assert "The label is lost." in world.evidence_of("Findings of this run")
    audit = world.reviewer.store.status(body["final_review"]["review"])
    assert audit.saves[0]["state"] == "saved" and audit.freshness["state"] != "stale"


def test_findings_stay_unread_while_the_switch_is_off(world):
    lead, _run = world.mixed()
    ok(world.end(lead))
    assert any("Shared memory is off" in left for left in world.left_out())


# ── What it never does ───────────────────────────────────────────────────────


def test_an_end_that_is_refused_spends_nothing(world):
    lead, run_id = world.run(**ONLY_FINAL)
    world.step(lead, "S1", "1.2")
    assert world.end(lead)[0] == 409
    ok(world.service.handle("abandon", {"step": "S1", "reason": "r"}, lead))
    ok(world.service.handle("hold", {"reason": "stop"}, lead))
    assert world.end(lead)[0] == 409
    assert world.rows() == [] and world.asked == 0 and world.launches == [] and world.fetched == []


def test_a_run_whose_final_review_was_not_chosen_ends_without_one(world):
    lead, run_id = world.mixed(steps=["1.2"], final=False)
    body = ok(world.end(lead))
    assert body == {"ok": True, "run": run_id, "state": "ended"} and world.rows() == [] and world.fetched == []


def test_a_run_that_delivered_nothing_is_incomplete_and_unsent(world):
    lead, run_id = world.run(**ONLY_FINAL)
    body = ok(world.end(lead))
    said = body["final_review"]
    assert (said["state"], said["reason"], said["sent"]) == ("incomplete", "evidence_missing", False)
    assert body["state"] == "ended" and world.launches == []


@pytest.mark.parametrize("why", ["off", "no_login"])
def test_a_reviewer_that_is_not_there_holds_nobody(world, why):
    lead, _run = world.mixed()
    if why == "off":
        world.on = False
    else:
        world.setup = lambda: world.bench.setup(login=None)
    body = ok(world.end(lead))
    assert body["final_review"]["reason"] == why and f"skipped ({why})" in body["note"] and world.launches == []


def test_a_broken_repository_is_named_and_stops_nothing(world):
    lead, run_id = world.mixed()
    git(world.root, "update-ref", "-d", "refs/remotes/origin/main")
    ok(world.end(lead))
    assert "What main holds of step S1 now (unreadable)" in world.left_out()
    assert world.lines()["step-1-2"].startswith("1.2 [merged]"), "the merge was proven when it landed"


def test_git_that_does_not_answer_in_time_sends_nothing(world, monkeypatch):
    lead, _run = world.mixed()
    monkeypatch.setattr(final_review, "READING_SECONDS", 0.0)
    body = ok(world.end(lead))
    assert body["final_review"]["reason"] == "evidence_missing" and world.launches == []


# ── While it runs, and after a stop ──────────────────────────────────────────


def test_work_that_moves_while_it_is_read_is_not_sent(world):
    lead, run_id = world.mixed()
    asked = world.reviews.send_review

    def send(reserved, evidence):
        found = evidence()
        world.commit("main", {"app.py": "reverted\n"})
        asked(reserved, lambda: found)

    world.reviews.send_review = send
    body = ok(world.end(lead))
    said = body["final_review"]
    assert (said["reason"], said["sent"]) == ("evidence_changed", False) and world.launches == []


def test_work_that_moves_during_the_wait_makes_the_report_stale(world):
    lead, run_id = world.mixed()
    world.hold()
    thread, said = world.end_beside(lead)
    world.commit("main", {"app.py": "reverted\n"})
    world.hold(False)
    thread.join()
    body = ok(said[0])
    freshness = world.reviewer.store.status(body["final_review"]["review"]).freshness
    assert body["state"] == "ended" and (freshness["state"], freshness["moved"]) == ("stale", "revision")
    assert freshness["now"] not in (None, body["final_review"]["revision"]) and world.fetched == [True, True]
    assert body["final_review"]["stale"] is True and "It is stale" in body["note"], "its lead hears it"
    assert world.view(run_id)["summaries"][0]["stale"] is True, "and the operator sees it on the plan"


def test_what_is_not_this_runs_moves_nothing(world):
    lead, run_id = world.mixed()
    world.hold()
    thread, said = world.end_beside(lead)
    world.commit("main", {"unrelated.py": "1\n"})
    world.plan["synced_at"] += 1
    mark_done(world.plan["plan"], "1.2", "PR 1", "2026-12-22")
    world.hold(False)
    thread.join()
    body = ok(said[0])
    assert world.reviewer.store.status(body["final_review"]["review"]).freshness["state"] != "stale"
    assert "stale" not in body["final_review"] and "stale" not in body["note"]


def test_the_end_waits_no_longer_than_approved(world):
    lead, run_id = world.mixed(wait_seconds=1)
    world.hold()
    thread, said = world.end_beside(lead)
    world.clock.now += 1
    thread.join(20)
    body = ok(said[0])
    assert body["state"] == "ended" and body["final_review"]["reason"] == "wait_over"
    world.hold(False)
    assert world.reviewer.wait(20) and world.final(run_id)[0]["state"] == "finished", "its result is still kept"


def test_two_ends_at_once_share_one_review_and_one_end(world):
    lead, run_id = world.mixed()
    world.hold()
    first, said = world.end_beside(lead)
    key = world.service.key_in(lead)
    second = threading.Thread(target=lambda: said.append(world.service.handle("end", {}, lead, key)))
    second.start()
    world.hold(False)
    first.join()
    second.join()
    assert sorted(status < 400 for status, _ in said) == [False, True]
    assert world.state(run_id) == "ended" and len(world.launches) == 1 and len(world.rows()) == 1


def test_a_hold_during_the_review_keeps_the_run_and_the_review(world):
    lead, run_id = world.mixed()
    world.hold()
    thread, said = world.end_beside(lead)
    ok(world.service.handle("hold", {"reason": "wait for me"}, lead))
    world.hold(False)
    thread.join()
    status, body = said[0]
    assert status == 409 and "held" in body["error"] and world.state(run_id) == "open"
    ok(world.service.handle("resume", {"operator_said": "go on"}, lead))
    assert ok(world.end(lead))["final_review"]["state"] == "finished"
    assert len(world.launches) == 1, "the same work is not reviewed again"


def test_a_lead_that_was_replaced_during_the_review_ends_nothing(world):
    lead, run_id = world.mixed()
    world.hold()
    thread, said = world.end_beside(lead)
    world.fake.drop(lead)
    fresh = ok(world.launch())["session"]
    ok(world.service.handle("adopt", {"run": run_id}, fresh))
    world.hold(False)
    thread.join()
    assert said[0][0] >= 400 and world.state(run_id) == "open"
    assert ok(world.end(fresh))["state"] == "ended" and len(world.launches) == 1


def test_after_a_restart_the_end_sends_nothing_again(world):
    lead, run_id = world.mixed()
    asked = world.reviews.send_review
    world.reviews.send_review = lambda *_args: (_ for _ in ()).throw(SystemExit)
    with pytest.raises(SystemExit):
        world.end(lead)
    assert asked and world.state(run_id) == "open"
    world.restart()
    body = ok(world.end(lead))
    assert (body["final_review"]["reason"], body["final_review"]["sent"]) == ("interrupted", False)
    assert world.launches == [] and len(world.rows()) == 1


def test_new_work_after_a_refused_end_is_a_new_revision(world):
    lead, run_id = world.mixed(calls_max=2)
    world.hold()
    thread, said = world.end_beside(lead)
    world.step(lead, "S4", None)
    world.hold(False)
    thread.join()
    assert said[0][0] == 409 and "S4" in said[0][1]["error"]
    head = world.commit("b4", {"more.py": "1\n"})
    world.close(run_id, "S4", close_facts={"claim": head})
    ok(world.end(lead))
    assert len(world.launches) == 2 and len({said["revision"] for said in world.final(run_id)}) == 2


# ── Its parts ────────────────────────────────────────────────────────────────


def test_the_room_is_shared_so_that_small_things_are_whole():
    assert _shares([10, 1000, 1000], 210) == [10, 100, 100] and _shares([5, 5], 100) == [5, 5] and _shares([], 9) == []
    text, short = _fold(_Piece("change", "x", (("=== a", "a" * 5000), ("=== b", "bbb")), {}), 1000)
    assert short == 1 and len(text) <= 1010 and text.endswith("=== b\nbbb")
    many = _Piece("change", "x", tuple((f"=== {n}", "a" * 500) for n in range(100)), {})
    text, short = _fold(many, 2000)
    assert short == 100 and "=== 0" in text and len(text) < 2200


def test_the_bridge_plugs_it_in_and_the_cli_waits_for_it(tmp_path, monkeypatch):
    rack, httpd = build_rack(tmp_path, monkeypatch)
    try:
        end = rack.handler.lead.reviews._callbacks.end
        assert end.__func__ is FinalReview.at_end
        assert end.__self__._reviews() is rack.handler.lead.reviews and end.__self__._store is rack.handler.reviews.store
    finally:
        httpd.shutdown()
        httpd.server_close()
    heard: dict = {}
    monkeypatch.setattr(lead_cli, "post", lambda verb, body, *, timeout: heard.update({verb: timeout}) or {"ok": True})
    lead_cli.end.callback("done")
    assert heard["end"] > LEAD_REVIEW_WAIT_SECONDS


def test_the_lead_hears_at_the_start_that_its_end_waits(world):
    lead = ok(world.launch(reviews={**CHOICE, "wait_seconds": 300}))["session"]
    assert "waits up to 5 min" in world.start(lead)["text"]
    world.step(lead, "S1", "1.2")
    ok(world.service.handle("abandon", {"step": "S1", "reason": "r"}, lead))
    assert "waits up to 5 min" in ok(world.service.handle("status", {}, lead))["text"]
