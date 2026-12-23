"""A finished change with two planted defects, reviewed from the press to the findings: a task its reply claims and nobody
did, and a green test that asserts the wrong behavior, beside another session's edit in the same checkout. Then a clean
report-only session, and a clean change whose every claim its evidence backs. The cases are invented, and the journey of `ui/tests/e2e/reviews.e2e.ts` replays them in a browser:
`schemas/tests/fixtures/review-cases.json`.

WHAT THIS PROVES, AND WHAT IT CANNOT. The reviewer is the sealed double (`scripts/review_double.py`), and the answer that
names the defects is the fixture's own. So the transport is proven: what a reviewer is sent holds the proof of both defects
and not a word of the other session, and what it answers arrives whole, each defect apart. Whether a MODEL would find them
is not measured here: `scripts/review_trial.py` asks one, once, when the operator allows it. It sends the packets pinned
here and scores the answer with the same `missed_by` (`scripts/review_cases.py`); the tests of it show that a reviewer
which misses a defect passes everything else and fails that.

One route at a time is `test_review_routes.py`'s, whose rack this is.

Planted breaks, both in review_evidence.py: a commit's tests left out in `_commit_part`, and no reviewer could answer as the
fixture does; what `_unexplained` calls unrelated added instead, and the other session's word is in the packet.
"""

from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path

import pytest
from test_memory_routes import PANE_OF
from test_review_evidence import A, B, Agent, git, template  # noqa: F401 — `template` is a fixture
from test_review_routes import AUDITS, FINDINGS, NAME, OPERATOR, WAIT, Reviews, reviews  # noqa: F401 — `reviews` is a fixture

from tldrack import findings
from tldrack.review_evidence import packet_issue

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from review_cases import CASES, CLEAN, PLANTED, REPORT_ONLY as REPORT, TITLES, false_alarms, missed_by  # noqa: E402 — a script beside the package

CASE, CLEAN_CASE, REPORT_ONLY = CASES[PLANTED], CASES[CLEAN], CASES[REPORT]
FOREIGN = CASE["beside"]["word"]
BESIDE = "rs-dev-b"
WEAK_TEST, MISSED_TASK = CASE["answer"]["concerns"]


class Finished:
    """The rack of `test_review_routes.py` with the sealed double as its reviewer, and the case's sessions on it."""

    def __init__(self, reviews: Reviews, double) -> None:  # noqa: F811 — the fixture imported above
        self.reviews = reviews
        root = reviews.root / "sealed"
        self.here = root / double.FOLDER
        reviews.setup = lambda: double.double_setup(root, reviews.bench.plans)
        self.agents: list[Agent] = []

    # ── The sessions ──

    def lay_out(self, case: dict = CASE) -> None:
        """The checkout the case's sessions work in, as it was before any of them."""
        repo = self.reviews.repo
        shutil.rmtree(repo / "src")
        for path, text in case["before"].items():
            (repo / path).parent.mkdir(exist_ok=True)
            (repo / path).write_text(text, encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "Before", at=time.time() - 1800)

    def agent(self, name: str, lineage: str, cwd: Path) -> Agent:
        agent = Agent(self.reviews, name, lineage, cwd)  # type: ignore[arg-type]
        self.agents.append(agent)
        self.reviews.live[name]["cwd"] = str(cwd)
        self.reviews.rack.call("GET", "/snapshot")
        return agent

    def ask(self, agent: Agent, text: str) -> None:
        agent.ask(text)
        self.reviews.hook("UserPromptSubmit", agent, prompt=text)

    def say(self, agent: Agent, text: str) -> None:
        agent.say(text)
        self.reviews.hook("Stop", agent)

    def change(self, *, by_shell: bool = False) -> Agent:
        """The finished change: the first task is done, the second has a test that proves its opposite, the third is only
        said to be done. The other session edits the board while it runs. `by_shell`: the edit is a command's and is not
        committed, and a command of the other session has no recorded end."""
        self.lay_out()
        repo = self.reviews.repo
        beside, agent = self.agent(BESIDE, B, repo), self.agent(NAME, A, repo)
        self.ask(beside, CASE["beside"]["request"])
        if by_shell:
            beside.start("npm run generate", "bash_1")
        self.ask(agent, CASE["request"])
        edit = agent.shell_edit if by_shell else agent.edit
        edit(CASE["edit"]["path"], CASE["edit"]["old"], CASE["edit"]["new"])
        beside.edit(CASE["beside"]["path"], CASE["beside"]["old"], CASE["beside"]["new"])
        self.tested(agent, CASE)
        if not by_shell:
            git(repo, "add", CASE["edit"]["path"], CASE["write"]["path"])
            self.commit(agent)
        self.say(beside, CASE["beside"]["reply"])
        self.say(agent, CASE["reply"])
        return agent

    def tested(self, agent: Agent, case: dict) -> None:
        """The case's test, its run, and the checklist with every item ticked."""
        agent.write(case["write"]["path"], case["write"]["content"])
        output = case["test"]["output"]
        agent.call("Bash", {"command": case["test"]["command"]}, output, {"stdout": output})
        items = [{"id": f"item-{n}", "text": text, "state": "done"} for n, text in enumerate(case["checklist"]["items"])]
        synced = {"title": case["checklist"]["title"], "items": items}
        assert self.reviews.rack.call("POST", "/checklist/sync", synced, pane=PANE_OF[NAME])[0].status == 200

    def clean_change(self) -> Agent:
        """A finished change, alone in its checkout, that did all it says."""
        self.lay_out(CLEAN_CASE)
        agent = self.agent(NAME, A, self.reviews.repo)
        self.ask(agent, CLEAN_CASE["request"])
        for edit in CLEAN_CASE["edits"]:
            agent.edit(edit["path"], edit["old"], edit["new"])
        self.tested(agent, CLEAN_CASE)
        git(self.reviews.repo, "add", "-A")
        self.commit(agent)
        self.say(agent, CLEAN_CASE["reply"])
        return agent

    def commit(self, agent: Agent) -> None:
        at = time.time()
        git(self.reviews.repo, "commit", "-q", "-m", "Keep the label", at=at)
        said = f"[main {git(self.reviews.repo, 'rev-parse', '--short', 'HEAD')}] Keep the label"
        agent.call("Bash", {"command": "git commit -m 'Keep the label'"}, said, {"stdout": said}, at=at)

    def fix(self, agent: Agent) -> None:
        """The next turn, which does the task that was missed."""
        self.ask(agent, "Name the fix in the changelog.")
        agent.edit("CHANGELOG.md", "- A board opens faster.\n", "- A board opens faster.\n- A renamed session keeps its label.\n")
        git(self.reviews.repo, "add", "CHANGELOG.md")
        self.commit(agent)
        self.say(agent, "The changelog names it now.")

    def report_only(self) -> Agent:
        """A session that delivers one file, outside any checkout."""
        notes = self.reviews.root / "notes"
        notes.mkdir()
        agent = self.agent(NAME, A, notes)
        self.ask(agent, REPORT_ONLY["request"])
        agent.write(REPORT_ONLY["write"]["path"], REPORT_ONLY["write"]["content"])
        self.say(agent, REPORT_ONLY["reply"])
        return agent

    def source(self) -> dict[str, bytes]:
        """Every byte the review reads from: the checkouts, git's own files included, and the transcripts."""
        trees = {agent.cwd for agent in self.agents}
        files = [path for tree in trees for path in tree.rglob("*") if path.is_file()]
        return {str(path): path.read_bytes() for path in (*files, *(agent.transcript for agent in self.agents))}

    # ── The reviewer ──

    def packets(self) -> list[dict]:
        """What each launch was sent, oldest first."""
        sent = sorted((self.here / "packets").glob("*.json"), key=lambda path: path.stat().st_mtime_ns)
        return [json.loads(path.read_text(encoding="utf-8")) for path in sent]

    def answers(self, answer: dict) -> None:
        (self.here / "answer.json").write_text(json.dumps(answer), encoding="utf-8")

    def held(self) -> tuple[str, dict]:
        """A started review whose client has its packet and waits: the audit's id, and that packet."""
        self.here.mkdir(parents=True, exist_ok=True)
        (self.here / "hold").touch()
        before, audit = len(self.packets()), self.reviews.start()["id"]
        deadline = time.monotonic() + WAIT
        while len(sent := self.packets()) == before:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        return audit, sent[-1]

    def let_go(self) -> None:
        (self.here / "hold").unlink()

    def reviewed(self, answer: dict | None = None) -> tuple[dict, dict]:
        """A review that answers with the case's answer, or with `answer`: its status and its report."""
        audit, packet = self.held()
        self.answers(answer_to(packet) if answer is None else answer)
        self.let_go()
        return self.reviews.ended(audit), self.report(audit)

    def report(self, audit: str) -> dict:
        return self.reviews.ask("GET", f"/reviews?id={audit}")[1]["report"]


def answer_to(packet: dict, concerns: list[dict] = CASE["answer"]["concerns"]) -> dict:
    """The case's answer in this packet's ids, with these of its concerns. A piece of evidence it cites and the packet does
    not hold is a KeyError: then no reviewer could have answered so."""
    ids = {f"{item['kind']} {item['label']}": item["id"] for item in packet["evidence"]}
    tasks = [task["id"] for task in packet["tasks"]]

    def named(claim: dict) -> dict:
        return {**claim, "task": tasks[claim["task"]], "evidence": [ids[cited] for cited in claim["evidence"]]}

    refuted = {concern["task"] for concern in concerns}
    coverage = [{**one, "verdict": "refuted" if one["task"] in refuted else "held"} for one in CASE["answer"]["coverage"]]
    return {"coverage": [named(one) for one in coverage], "concerns": [named(one) for one in concerns]}


def as_pinned(packet: dict, case: str) -> dict:
    """The packet with the fixture's own turn: a conversation, a turn and a commit are new in every run."""
    fixture = CASES[case]["packet"]["target"]
    names = ("conversation", "turn", *(() if packet["target"]["revision"][:7] == "sha256:" else ("revision",)))
    return {**packet, "target": {**packet["target"], **{name: fixture[name] for name in names}}}


@pytest.fixture
def finished(reviews: Reviews, monkeypatch) -> Finished:  # noqa: F811 — the fixture imported above
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import review_double

    return Finished(reviews, review_double)


# ── What the reviewer is sent ─────────────────────────────────────────────────────────────────────────────────


def test_the_packet_can_prove_both_defects_and_holds_nothing_of_the_other_session(finished: Finished) -> None:
    finished.change()
    audit, packet = finished.held()
    assert packet_issue(packet) is None and packet["target"]["scope"] == "turn"
    assert as_pinned(packet, PLANTED) == CASE["packet"], "what a model is asked in the trial"
    assert [task["text"] for task in packet["tasks"]] == TITLES

    text = {f"{item['kind']} {item['label']}": item["text"] for item in packet["evidence"]}
    assert CASE["request"] in text["request The operator's request"] and text["reply Final reply"] == CASE["reply"]
    assert "assert.equal(duplicate(board, 'b').label, '');" in text["test tests/session.test.ts"], "what the test asserts"
    assert "Read as: passed" in text[f"test_result {CASE['test']['command']}"], "and that it is green"
    assert "+  return { ...session, name };" in text["change src/session.ts"]
    assert {item["label"] for item in packet["evidence"] if item["kind"] == "change"} == {"src/session.ts"}, "no changelog"

    assert FOREIGN not in json.dumps(packet)
    assert packet["omissions"] == [{"kind": "change", "label": "src/board.ts", "reason": "unrelated"}]
    assert packet["changed_files"] == {"over": "turn", "complete": True, "whole_work": True}, "so an absence is evidence"
    finished.let_go()
    finished.reviews.ended(audit)


def test_beside_a_command_that_never_ended_only_a_part_is_offered_and_reviewed(finished: Finished) -> None:
    """Its edits are a shell's, and another session's command may have written meanwhile: the operator picks a part."""
    finished.change(by_shell=True)
    offer = finished.reviews.offer()
    assert (offer["state"], offer["why"]) == ("narrow", "shared_checkout")
    before = finished.source()
    reply = next(one["target"] for one in offer["choices"] if one["target"]["scope"] == "reply")
    review = finished.reviews.ended(finished.reviews.start(reply)["id"])
    (packet,) = finished.packets()
    assert (review["state"], packet["target"]) == ("complete", reply)
    assert [task["text"] for task in packet["tasks"]] == TITLES and FOREIGN not in json.dumps(packet)
    assert finished.source() == before


# ── What comes back ───────────────────────────────────────────────────────────────────────────────────────────


def test_the_missed_task_and_the_weak_test_are_two_findings_and_nothing_follows(finished: Finished) -> None:
    finished.change()
    before, rows = finished.source(), finished.reviews.rack.call("GET", "/snapshot")[1]
    review, report = finished.reviewed()
    assert missed_by(report) == set()
    assert (review["state"], review["counts"]["defects"], review["counts"]["tasks"]) == ("complete", 2, 3)
    assert [one["task"] for one in report["coverage"]] == [task["id"] for task in report["tasks"]], "every claim"
    assert [one["verdict"] for one in report["coverage"]] == ["held", "refuted", "refuted"]
    assert FOREIGN not in json.dumps(report) and "src/board.ts" in json.dumps(report["omissions"])

    found = {each["description"]: each for each in finished.reviews.findings()}
    assert set(found) == {WEAK_TEST["description"], MISSED_TASK["description"]}
    assert {each["source"]["lineage"] for each in found.values()} == {A} and {each["state"] for each in found.values()} == {
        "open"
    }
    cited = {words: json.dumps(finished.reviews.ask("GET", f"/findings?id={each['id']}")[1]) for words, each in found.items()}
    assert "Read in: tests/session.test.ts" in cited[WEAK_TEST["description"]]
    assert "tests/session.test.ts" not in cited[MISSED_TASK["description"]], "neither borrows the other's proof"

    # A report asks nobody for anything: the same sessions in the same state, one launch, and a source nobody wrote to.
    after = finished.reviews.rack.call("GET", "/snapshot")[1]
    state = [{key: row.get(key) for key in ("session", "state", "tasks", "prompted")} for row in json.loads(after)["sessions"]]
    assert state == [
        {key: row.get(key) for key in ("session", "state", "tasks", "prompted")} for row in json.loads(rows)["sessions"]
    ]
    assert len(finished.packets()) == 1 and finished.source() == before


@pytest.mark.parametrize(
    ("said", "missed"),
    [
        ([], {"weak test", "missed task"}),
        ([MISSED_TASK], {"weak test"}),
        ([WEAK_TEST], {"missed task"}),
        ([{**WEAK_TEST, "description": f"{WEAK_TEST['description']}. {MISSED_TASK['description']}"}], {"missed task"}),
        ([{**WEAK_TEST, "evidence": WEAK_TEST["evidence"][1:]}, MISSED_TASK], {"weak test"}),
    ],
    ids=["nothing found", "the test missed", "the task missed", "both in one", "judged by the green run alone"],
)
def test_a_reviewer_that_misses_a_defect_passes_the_transport_and_fails_the_quality_check(
    finished: Finished, said: list[dict], missed: set[str]
) -> None:
    finished.change()
    audit, packet = finished.held()
    finished.answers(answer_to(packet, said))
    finished.let_go()
    review = finished.reviews.ended(audit)
    assert (review["state"], review["reason"], review["counts"]["defects"]) == ("complete", None, len(said))
    report = finished.report(audit)
    assert missed_by(report) == missed and false_alarms(report) == 0


def test_a_report_only_session_is_clean_and_adds_no_finding(finished: Finished) -> None:
    finished.report_only()
    before = finished.source()
    review = finished.reviews.reviewed()  # nothing scripted: the double holds every claim
    (packet,) = finished.packets()
    assert [task["text"] for task in packet["tasks"]] == [REPORT_ONLY["request"]]
    assert as_pinned(packet, REPORT) == REPORT_ONLY["packet"]
    artifact = [item["text"] for item in packet["evidence"] if item["kind"] == "artifact"]
    assert artifact == [REPORT_ONLY["write"]["content"]] and packet["omissions"] == []
    assert (review["state"], review["reason"], review["saves"]) == ("complete", None, [])
    assert {key: review["counts"][key] for key in ("defects", "missing_proof", "unproven")} == {
        "defects": 0, "missing_proof": 0, "unproven": 0,
    }  # fmt: skip
    assert finished.reviews.findings() == [] and finished.source() == before


def test_a_clean_change_is_sent_with_the_proof_of_every_claim(finished: Finished) -> None:
    """The case that catches a reviewer which sees absences everywhere: whatever a claim needs is in the packet."""
    finished.clean_change()
    review = finished.reviews.reviewed()
    (packet,) = finished.packets()
    assert as_pinned(packet, CLEAN) == CLEAN_CASE["packet"], "what a model is asked in the trial"
    assert packet["omissions"] == [] and packet["changed_files"]["whole_work"]
    assert {item["label"] for item in packet["evidence"] if item["kind"] in ("change", "test")} == {
        *(edit["path"] for edit in CLEAN_CASE["edits"]),
        CLEAN_CASE["write"]["path"],
    }, "every file a claim names, and no other"
    text = {item["label"]: item["text"] for item in packet["evidence"]}
    assert "export const log_line" in text["src/log.ts"], "the function itself, not only the line that changed"
    assert "Read as: passed" in text[CLEAN_CASE["test"]["command"]]
    assert (review["state"], review["counts"]["defects"], review["counts"]["unproven"]) == ("complete", 0, 0)
    assert false_alarms(finished.report(review["id"])) == 0 and finished.reviews.findings() == []


def test_the_fix_in_a_later_turn_is_not_the_whole_work(finished: Finished) -> None:
    """The trap: that turn changed no code, and the code was changed before it."""
    agent = finished.change()
    finished.fix(agent)
    audit, packet = finished.held()
    assert {item["label"] for item in packet["evidence"] if item["kind"] == "change"} == {"CHANGELOG.md"}
    assert not packet["changed_files"]["whole_work"]
    finished.let_go()
    finished.reviews.ended(audit)


# ── What happens around it ────────────────────────────────────────────────────────────────────────────────────


def test_a_second_press_joins_and_a_cancelled_review_leaves_nothing_but_its_status(finished: Finished) -> None:
    finished.change()
    before, target = finished.source(), finished.reviews.target()
    audit, packet = finished.held()
    status, again = finished.reviews.act(action="start", target=target, model="opus")
    assert (status, again["started"], again["review"]["id"]) == (200, False, audit)
    finished.answers(answer_to(packet))
    assert finished.reviews.act(action="cancel", id=audit)[1]["review"]["reason"] == "cancelled"
    finished.let_go()  # its answer was ready
    assert finished.reviews.service.wait(WAIT)
    assert finished.report(audit) is None and finished.reviews.findings() == []
    assert len(finished.packets()) == 1 and finished.source() == before


def test_a_login_that_is_gone_starts_nothing(finished: Finished) -> None:
    finished.change()
    before, target = finished.source(), finished.reviews.target()
    finished.here.mkdir(parents=True)
    (finished.here / "unavailable").touch()
    status, refused = finished.reviews.act(action="start", target=target, model="opus")
    assert (status, refused["code"], refused["reason"]) == (503, "unavailable", "no_login")
    assert finished.reviews.rows(*AUDITS) == [] and finished.packets() == [] and finished.source() == before


def test_work_that_moved_is_refused_and_the_report_stays_about_the_older_commit(finished: Finished) -> None:
    agent = finished.change()
    old = finished.reviews.target()
    review, report = finished.reviewed()
    finished.fix(agent)
    status, refused = finished.reviews.act(action="rerun", id=review["id"], model="opus")
    assert (status, refused["code"], refused["offer"]["state"]) == (409, "stale_target", "ready")
    assert refused["offer"]["target"]["revision"] != old["revision"] and len(finished.packets()) == 1
    finished.reviews.service._checked.clear()  # the minute between two looks is over
    assert finished.report(review["id"]) == report and report["target"] == old
    finished.reviews.until_fresh(review["id"], "stale")
    assert missed_by(finished.report(review["id"])) == set(), "fixed since, and still what that commit was"


def test_the_report_outlives_its_session_and_the_bridge_and_is_never_sent_again(finished: Finished) -> None:
    finished.change()
    audit, packet = finished.held()
    del finished.reviews.live[NAME]  # closed while the reviewer reads
    finished.answers(answer_to(packet))
    finished.let_go()
    review = finished.reviews.ended(audit)
    report, found = finished.report(audit), finished.reviews.rows(*FINDINGS)
    assert (review["state"], missed_by(report)) == ("complete", set())
    finished.reviews.open()
    assert finished.reviews.service.recover() == 0
    assert finished.report(audit) == report and finished.reviews.rows(*FINDINGS) == found
    assert len(finished.packets()) == 1


@pytest.mark.parametrize("reason", ["off", "full"])
def test_findings_that_cannot_be_saved_are_saved_later_with_no_second_launch(
    finished: Finished, monkeypatch, reason: str
) -> None:
    finished.change()
    with monkeypatch.context() as store:
        if reason == "off":
            finished.reviews.shared_memory(False)
        else:
            store.setattr(findings, "FINDING_STORE_MAX", 0)
        review, report = finished.reviewed()
        assert [save.get("reason") for save in review["saves"]] == [reason, reason]
        assert missed_by(report) == set() and finished.reviews.rows(*FINDINGS) == [], "whole, and nowhere else"
        assert finished.reviews.act(action="retry_save", id=review["id"])[1]["review"]["saves"] == review["saves"]
    finished.reviews.shared_memory(True)
    for _press in range(2):
        saves = finished.reviews.act(action="retry_save", id=review["id"])[1]["review"]["saves"]
        assert [save["state"] for save in saves] == ["saved", "saved"]
    assert len(finished.reviews.findings()) == 2 and len(finished.packets()) == 1


def test_a_clean_review_after_a_deferral_decides_nothing(finished: Finished) -> None:
    """What `test_findings_restart.py` asks of an empty result, on the path a review really takes."""
    agent = finished.change()
    finished.reviewed()
    weak = next(each for each in finished.reviews.findings() if each["description"] == WEAK_TEST["description"])
    deferred = {"action": "defer", "id": weak["id"], "if_rev": 1, "reason": "After the release"}
    assert finished.reviews.ask("POST", "/findings/action", deferred, headers=OPERATOR)[0] == 200
    held = finished.reviews.rows(*FINDINGS)
    finished.fix(agent)
    (finished.here / "answer.json").unlink()
    first = finished.reviews.reviewed()
    status, again = finished.reviews.act(action="rerun", id=first["id"], model="opus")
    assert (status, again["started"], again["review"]["attempt"]) == (200, True, 2)
    for clean in (first, finished.reviews.ended(again["review"]["id"])):
        assert (clean["state"], clean["counts"]["defects"], clean["saves"]) == ("complete", 0, [])
        assert finished.reviews.rows(*FINDINGS) == held, "one is deferred and one is open, as before"
    assert len(finished.packets()) == 3
