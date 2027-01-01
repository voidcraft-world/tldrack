"""`/reviews` over real HTTP: one press is one attempt, and it ends in one report or a reason. The turn is real (a
transcript, hooks and a git checkout of its own), the rack is `test_memory_routes.py`'s, and the reviewer is a script made
here: no model, no login and no other host. Every session, text and credential is invented.

The parts have their own tests: the evidence, the launch and the sandbox, the store, the findings.
"""

from __future__ import annotations

import copy
import json
import math
import shutil
import sqlite3
import subprocess
import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from test_memory_routes import EVIL, PANE_OF, Rack, bare, build_rack, live_rows  # noqa: F401 — `bare` is a fixture
from test_review_codex import CHANGED, Codex
from test_review_evidence import A, B, Agent, git, template  # noqa: F401 — `template` is a fixture
from test_review_pulls import SLUG, GitHub, created
from test_reviewer import SESSION, TOKEN, Bench, Unheld, stream

from tldrack import main as main_module
from tldrack import review_service, transcript
from tldrack.auto_reviews import AutoReviewStore
from tldrack.claude_cli import PlanLedger
from tldrack.decision_secret import SECRET_HEADER
from tldrack.features import ADVERSARIAL_REVIEW, AUTO_REVIEWS, SHARED_MEMORY
from tldrack.findings import FindingStore
from tldrack.review_service import UNAVAILABLE, ReviewService, finding_submission
from tldrack.review_store import NoReportEnd, ReviewStore
from tldrack.review_wire import REVIEW_BODY_MAX_BYTES, REVIEWS_ACTION_ROUTE, REVIEWS_AUTO_ROUTE, AutoView
from tldrack.profiles import SHED_ENV, Profile, ProfileRegistry
from tldrack.review_login import login_path, write_login
from tldrack.reviewer import ReviewLogin, ReviewRun, ReviewSetup
from tldrack.usage import UsageLimitsStore
from tldrack.session_records import SessionRecordStore

FIXTURE = json.loads((Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/reviews.json").read_text(encoding="utf-8"))
PAGE = "http://127.0.0.1:7791"
OPERATOR = {"Origin": PAGE, SECRET_HEADER: "s" * 43}
NAME, PANE = "rs-dev-a", PANE_OF["rs-dev-a"]
MISSING = "audit-ffffffffffff"
READS = (
    "/reviews",
    f"/reviews?id={MISSING}",
    "/reviews/capability",
    f"/reviews/offer?lineage={A}",
    f"/reviews/status?id={MISSING}",
    REVIEWS_AUTO_ROUTE,
)
WAIT = 20.0

#: The reviewer: it notes that it ran and with which session id, may wait to be let go, and answers about the packet it
#: got. Each line of `defects` is a defect of the first task.
REVIEWER = """
here = {here!r}
open(here + "/launches", "a").write(sys.argv[sys.argv.index("--session-id") + 1] + "\\n")
while os.path.exists(here + "/hold"):
    time.sleep(0.01)
defects = open(here + "/defects").read().splitlines()
read = [packet["evidence"][-1]["id"]]
first = packet["tasks"][0]["id"]
coverage = [
    dict(task=task["id"], verdict="refuted" if defects and task["id"] == first else "held", checked="Looked for it", evidence=read)
    for task in packet["tasks"]
]
concerns = [
    dict(kind="defect", task=first, location="src/rename.ts", description=words, impact="A bare name", example="Rename twice",
         evidence=read, next_check="Read the label")
    for words in defects
]
out({printed!r}.replace('"ANSWER"', json.dumps(dict(coverage=coverage, concerns=concerns))))
"""


class Reviews:
    """The rack, one session on it, the reviewer, and the operator's page."""

    def __init__(self, root: Path, build, bench: Bench) -> None:
        self.root, self.build, self.bench = root, build, bench
        self.setup = bench.setup
        self.claude, self.repo = root / ".claude-a", root / "repo"
        self.agents: dict[str, Agent] = {}
        self.tracker = self  # an Agent tells its tracker of each entry; here the hooks do, when the turn moves
        self.rack: Rack
        self.live: dict[str, dict]
        self.open()
        (bench.tmp_path / "launches").write_text("")
        self.finds("The label is lost on the second rename")
        bench.does(REVIEWER.format(here=str(bench.tmp_path), printed=stream("ANSWER")))

    def open(self) -> None:
        """A bridge on this rack's files: the first one, or the next after a restart."""
        self.rack, self.live = self.build(lambda: self.setup())

    def update(self, _name: str, _path: str) -> None:
        pass

    @property
    def service(self) -> ReviewService:
        return self.rack.handler.reviews

    @property
    def store(self) -> ReviewStore:
        return self.service.store

    # ── The session ──

    def hook(self, event: str, agent: Agent, **more) -> dict:
        payload = {"session_id": agent.conversation, "transcript_path": str(agent.transcript), "cwd": str(agent.cwd), **more}
        response, text = self.rack.call("POST", f"/hook?event={event}", payload, pane=PANE_OF[agent.name])
        assert response.status == 200, text
        return json.loads(text)

    def turn(self, words: str = "line twenty", *, agent: Agent | None = None, at: float | None = None) -> Agent:
        """One finished turn that committed an edit. Its commit says its id, as git does unless it is told to be quiet: the
        reflog counts whole seconds, and two turns made here can commit within one, which no two turns of a model do."""
        agent = agent or Agent(self, NAME, A, self.repo)  # type: ignore[arg-type]
        self.rack.call("GET", "/snapshot")  # a session's record starts with its first snapshot pass
        agent.ask(f"Write {words}")
        self.hook("UserPromptSubmit", agent, prompt=f"Write {words}")
        old = (self.repo / "src/rename.ts").read_text(encoding="utf-8").splitlines()[19]
        agent.edit("src/rename.ts", f"{old}\n", f"{words}\n")
        git(self.repo, "add", "-A")
        at = time.time() if at is None else at
        git(self.repo, "commit", "-q", "-m", "A change", at=at)
        said = f"[main {git(self.repo, 'rev-parse', '--short', 'HEAD')}] A change"
        agent.call("Bash", {"command": "git commit -m 'A change'"}, said, {"stdout": said}, at=at)
        agent.say(f"Done: {words}.")
        self.hook("Stop", agent)
        return agent

    # ── The reviewer ──

    def finds(self, *defects: str) -> None:
        (self.bench.tmp_path / "defects").write_text("\n".join(defects))

    @property
    def launches(self) -> list[str]:
        return (self.bench.tmp_path / "launches").read_text().split()

    def hold(self, held: bool = True) -> None:
        (self.bench.tmp_path / "hold").touch() if held else (self.bench.tmp_path / "hold").unlink()

    # ── The page ──

    def ask(self, method: str, path: str, body: object = None, **kwargs) -> tuple[int, dict]:
        response, text = self.rack.call(method, path, body, **kwargs)
        assert response.getheader("Cache-Control") == "no-store", path
        return response.status, json.loads(text)

    def act(self, headers: dict | None = None, **body) -> tuple[int, dict]:
        return self.ask("POST", REVIEWS_ACTION_ROUTE, body, headers=OPERATOR if headers is None else headers)

    def offer(self) -> dict:
        status, offer = self.ask("GET", f"/reviews/offer?lineage={A}")
        assert status == 200, offer
        return offer

    def target(self) -> dict:
        offer = self.offer()
        assert offer["state"] == "ready", offer
        return offer["target"]

    def start(self, target: dict | None = None) -> dict:
        status, reply = self.act(action="start", target=target or self.target(), model="opus")
        assert status == 200 and reply["started"], reply
        return reply["review"]

    def running(self) -> str:
        """A held reviewer: sent, and its client is up."""
        self.hold()
        audit = self.start()["id"]
        self.until(audit, "running")
        deadline = time.monotonic() + WAIT
        while not self.launches:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        return audit

    def status(self, audit: str) -> dict:
        return self.ask("GET", f"/reviews/status?id={audit}")[1]["review"]

    def until(self, audit: str, *states: str) -> dict:
        deadline = time.monotonic() + WAIT
        while (found := self.status(audit))["state"] not in states:
            assert time.monotonic() < deadline, found
            time.sleep(0.01)
        return found

    def until_fresh(self, audit: str, state: str) -> None:
        """A look runs beside the answer that asked for it: a later status says what it found."""
        deadline = time.monotonic() + WAIT
        while self.status(audit)["freshness"]["state"] != state:
            assert time.monotonic() < deadline
            time.sleep(0.01)

    def ended(self, audit: str) -> dict:
        """The audit once its thread is done: its saves were tried and its freshness was looked at."""
        self.until(audit, "complete", "incomplete")
        assert self.service.wait(WAIT)
        return self.status(audit)

    def reviewed(self) -> dict:
        return self.ended(self.start()["id"])

    def findings(self) -> list[dict]:
        return self.rack.call("GET", "/findings")[1] and json.loads(self.rack.call("GET", "/findings")[1])["findings"]

    def shared_memory(self, on: bool) -> None:
        self.rack.switches.save({"set": {SHARED_MEMORY: on}})

    def rows(self, *tables: str) -> list[tuple]:
        with self.store.db.read() as conn:
            return [tuple(row) for name in tables for row in conn.execute(f"SELECT * FROM {name}").fetchall()]


AUDITS = ("review_audits", "review_reports")
FINDINGS = ("findings", "finding_entries")


@pytest.fixture
def reviews(tmp_path: Path, template: Path, monkeypatch) -> Iterator[Reviews]:  # noqa: F811 — the fixture imported above
    root = tmp_path.resolve()
    # git tidies the template in the background after its commit, and a lock of that can go while it is copied.
    shutil.copytree(template, root / "repo", ignore=shutil.ignore_patterns("*.lock"))
    (root / "bench").mkdir()
    opened: list[tuple[Rack, object]] = []

    def build(setup) -> tuple[Rack, dict[str, dict]]:
        records = SessionRecordStore(root / "records.json")
        rack, httpd = build_rack(root, monkeypatch, records=records, review_setup=setup)
        opened.append((rack, httpd))
        rack.switches.save({"set": {ADVERSARIAL_REVIEW: True}})  # off on a new rack: § Off, and no login
        live = live_rows(root)
        # The others work elsewhere: a checkout two sessions share is the evidence's own test.
        for name, row in live.items():
            row["cwd"] = str(root / "repo") if name == NAME else str(root)
        monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: copy.deepcopy(live))
        return rack, live

    transcript.configure_transcript_roots([str(root / ".claude-a")])
    yield Reviews(root, build, Bench(root / "bench"))
    transcript.configure_transcript_roots(())
    (root / "bench" / "hold").unlink(missing_ok=True)
    for rack, httpd in opened:
        rack.handler.reviews.stop()
        httpd.shutdown()
        httpd.server_close()


# ── A branch ──────────────────────────────────────────────────────────────────────────────────────────────────


def on_a_branch(reviews: Reviews) -> tuple[Agent, dict]:
    """Two finished turns on a branch of the session's own, and the offer they get."""
    git(reviews.repo, "switch", "-q", "-c", "fix/label")
    agent = reviews.turn("the big change", at=time.time() - 2)
    agent = reviews.turn("the small fix", agent=agent)
    return agent, reviews.offer()


def test_a_branch_is_offered_beside_its_last_turn_and_one_press_reviews_what_was_picked(reviews: Reviews) -> None:
    _, offer = on_a_branch(reviews)
    branch = offer["branch"]
    assert (offer["state"], branch["target"]["scope"], branch["name"]) == ("ready", "branch", "fix/label")
    assert (branch["commits"], branch["files"]) == (2, 1)
    assert reviews.launches == [] and reviews.rows(*AUDITS) == [], "an offer sends nothing and stores nothing"
    whole = reviews.ended(reviews.start(branch["target"])["id"])
    assert (whole["state"], whole["target"]) == ("complete", branch["target"]) and len(reviews.launches) == 1
    again = reviews.offer()
    assert (again["branch"]["latest"], again["latest"]) == (whole["id"], None), "the turn has no review of its own yet"
    turn = reviews.ended(reviews.start(offer["target"])["id"])
    assert turn["target"] == offer["target"] and len(reviews.launches) == 2


def test_a_branch_that_moved_since_its_offer_is_offered_again_and_not_sent(reviews: Reviews) -> None:
    _, offer = on_a_branch(reviews)
    target = offer["branch"]["target"]
    (reviews.repo / "src/rename.ts").write_text("edited since\n", encoding="utf-8")
    status, reply = reviews.act(action="start", target=target, model="opus")
    assert (status, reply["code"]) == (409, "stale_target")
    assert reply["offer"]["branch"]["target"]["revision"] != target["revision"]
    assert reviews.launches == [] and reviews.rows(*AUDITS) == []


def test_a_branchs_report_is_read_once_its_session_and_its_checkout_are_gone(reviews: Reviews) -> None:
    _, offer = on_a_branch(reviews)
    audit = reviews.ended(reviews.start(offer["branch"]["target"])["id"])["id"]
    held = reviews.ask("GET", f"/reviews?id={audit}")[1]["report"]
    del reviews.live[NAME]
    shutil.rmtree(reviews.repo)
    reviews.open()
    status, detail = reviews.ask("GET", f"/reviews?id={audit}")
    assert (status, detail["report"], detail["review"]["target"]["scope"]) == (200, held, "branch") and held["coverage"]


def on_a_pull_request(reviews: Reviews) -> tuple[Agent, GitHub, dict]:
    """A session whose work is merged and which is at work again, so its turn and its branch offer nothing."""
    agent = reviews.turn("the change")
    git(reviews.repo, "remote", "add", "origin", f"https://github.com/{SLUG}.git")
    git(reviews.repo, "update-ref", "refs/remotes/origin/main", "HEAD~1")
    created(agent, 12)
    github = GitHub()
    github.has(12, git(reviews.repo, "rev-parse", "HEAD"))
    reviews.service._pulls.gh = github
    agent.ask("And the next thing")
    reviews.hook("UserPromptSubmit", agent, prompt="And the next thing")
    return agent, github, reviews.offer()


def test_a_pull_request_is_reviewed_while_its_session_works_on(reviews: Reviews) -> None:
    _, _, offer = on_a_pull_request(reviews)
    assert (offer["state"], offer["reason"]) == ("none", "busy")
    (pull,) = offer["pulls"]
    assert (pull["number"], pull["state"], pull["latest"]) == (12, "merged", None) and reviews.launches == []
    done = reviews.ended(reviews.start(pull["target"])["id"])
    assert (done["state"], done["target"], done["freshness"]["state"]) == ("complete", pull["target"], "current")
    assert reviews.offer()["pulls"][0]["latest"] == done["id"]


def test_a_pull_request_that_moved_or_was_never_the_sessions_is_not_sent(reviews: Reviews) -> None:
    _, github, offer = on_a_pull_request(reviews)
    target = offer["pulls"][0]["target"]
    github.has(12, git(reviews.repo, "rev-parse", "HEAD~1"))
    github.has(77, target["revision"])
    for wrong in (target, {**target, "turn": "pr-77"}):
        status, reply = reviews.act(action="start", target=wrong, model="opus")
        assert (status, reply["code"]) == (409, "stale_target"), reply
    assert reviews.launches == [] and reviews.rows(*AUDITS) == []


@pytest.mark.parametrize(("on", "reason"), [(False, "off"), (True, "no_login")])
def test_with_the_switch_off_or_no_login_a_branch_is_not_sent(real: Reviews, on: bool, reason: str) -> None:
    _, offer = on_a_branch(real)
    switch(real, on)
    status, reply = real.act(action="start", target=offer["branch"]["target"], model="opus")
    assert (status, reply["code"], reply["reason"]) == (503, "unavailable", reason)
    assert real.launches == [] and real.rows(*AUDITS) == []


# ── Automatic reviews ─────────────────────────────────────────────────────────────────────────────────────────

AUTO = json.loads((Path(__file__).resolve().parents[2] / "schemas/tests/fixtures/reviews-auto.json").read_text(encoding="utf-8"))


def features(reviews: Reviews, **said: bool) -> None:
    assert reviews.rack.call("POST", "/features", {"set": said}, headers=OPERATOR)[0].status == 200


def auto_view(reviews: Reviews) -> dict:
    status, view = reviews.ask("GET", REVIEWS_AUTO_ROUTE)
    assert status == 200 and set(view) == set(AutoView.__annotations__)
    return view


@pytest.mark.parametrize("on", [False, True])
def test_the_limit_of_a_day_is_the_operators_with_reviews_on_or_off(reviews: Reviews, on: bool) -> None:
    features(reviews, **{ADVERSARIAL_REVIEW: on})
    assert auto_view(reviews)["limit"] == 40
    for case in AUTO["limits"]:
        reply = reviews.act(headers={"Origin": PAGE} if "as" in case else None, **case["request"])
        # Whose words a refusal has is the guard's business: a page reads its code.
        assert (reply[0], {**reply[1], "error": None}) == (case["status"], {"error": None, **case["reply"]} | {"error": None}), (
            case["note"]
        )
    kept = [case["reply"]["limit"] for case in AUTO["limits"] if case["status"] == 200][-1]
    for case in AUTO["invalid_limits"]:
        status, reply = reviews.act(**case["request"])
        assert (status, reply["code"]) == (400, "invalid"), case["why"]
    assert auto_view(reviews)["limit"] == kept


def test_the_view_answers_off_and_has_the_moment_it_went_on(reviews: Reviews) -> None:
    features(reviews, **{ADVERSARIAL_REVIEW: False, SHARED_MEMORY: False})
    view = auto_view(reviews)
    assert (view["on"], view["since"], view["waits"]) == (False, None, "off")
    assert view["needs"] == [ADVERSARIAL_REVIEW, SHARED_MEMORY]
    before = time.time()
    features(reviews, **{ADVERSARIAL_REVIEW: True, SHARED_MEMORY: True, AUTO_REVIEWS: True})
    view = auto_view(reviews)
    assert view["on"] and view["needs"] == [] and before <= view["since"] <= time.time()
    reviews.open()  # the next bridge, which is not a switch
    main_module.open_reviews(reviews.service, None, reviews.rack.handler.auto_reviews)
    assert auto_view(reviews)["since"] == view["since"]
    features(reviews, **{AUTO_REVIEWS: False})
    assert auto_view(reviews)["since"] is None


@pytest.mark.parametrize("on", [True, False], ids=["RUN", "PAUSE"])
def test_a_switch_is_answered_while_the_file_is_busy(reviews: Reviews, monkeypatch, on: bool) -> None:
    """It is saved by then, and no answer would say that the bridge is down. When it was pressed is written a little later."""
    needs = {ADVERSARIAL_REVIEW: True, SHARED_MEMORY: True}
    features(reviews, **needs, **{AUTO_REVIEWS: not on})

    def locked(*_asked) -> bool:
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as busy:
        busy.setattr(AutoReviewStore, "switched", locked)
        pressed = time.time()
        features(reviews, **{AUTO_REVIEWS: on})
        answered = time.time()
    assert auto_view(reviews)["on"] is on
    auto = reviews.rack.handler.auto_reviews
    assert (auto.store.since() is None) is on, "not yet"
    auto.tick()
    since = auto.store.since()
    assert pressed <= since <= answered if on else since is None


def test_a_rename_says_whose_the_name_is(reviews: Reviews, monkeypatch) -> None:
    """By the session that has it now: a closed one can have had it before (`AutoReviews.rename`)."""
    said: list[tuple] = []
    monkeypatch.setattr(reviews.rack.handler.auto_reviews, "rename", lambda *names: said.append(names))
    lineage = main_module.list_tmux_sessions()[NAME]["lineage"]["id"]
    with monkeypatch.context() as patch:
        patch.setattr(main_module.subprocess, "run", lambda *_args, **_kwargs: subprocess.CompletedProcess([], 0, "", ""))
        response, text = reviews.rack.call("POST", "/rename-session", {"session": NAME, "name": "rs-dev-z"})
    assert response.status == 200, text
    assert said == [(NAME, "rs-dev-z", lineage)]


def test_the_view_takes_no_query_and_answers_no_other_page(reviews: Reviews) -> None:
    assert reviews.ask("GET", f"{REVIEWS_AUTO_ROUTE}?id={MISSING}")[1]["code"] == "invalid"
    assert reviews.ask("GET", REVIEWS_AUTO_ROUTE, headers=EVIL)[0] == 403


def test_a_pull_request_a_session_opens_is_reviewed_with_no_press(reviews: Reviews) -> None:
    """The whole way, from the hook: a `gh pr create`, a look, one launch. Its defect is a finding that has the link."""
    features(reviews, **{ADVERSARIAL_REVIEW: True, SHARED_MEMORY: True, AUTO_REVIEWS: True})
    auto = reviews.rack.handler.auto_reviews
    agent = reviews.turn()
    head = git(reviews.repo, "rev-parse", "HEAD")
    git(reviews.repo, "remote", "add", "origin", f"https://github.com/{SLUG}.git")
    git(reviews.repo, "update-ref", "refs/remotes/origin/main", "HEAD~1")
    github = GitHub()
    opened = datetime.now(timezone.utc) + timedelta(seconds=1)
    github.has(12, head, state="OPEN", createdAt=opened.isoformat().replace("+00:00", "Z"), headRefName="fix/label")
    auto.pulls.gh = github
    assert auto._thread is None, "only a bridge that serves starts it"
    reviews.hook("PreToolUse", agent, tool_name="Bash", tool_input={"command": "ls"}, agent_id="a1")
    assert not auto._arms
    reviews.hook("PreToolUse", agent, tool_name="Bash", tool_input={"command": "gh pr create --fill"}, agent_id="a1")
    assert [arm.session for arm in auto._arms] == [NAME], "a subagent's is its session's"
    created(agent, 12)
    auto.tick()
    row = auto_view(reviews)["recent"][0]
    assert (row["number"], row["repo"], row["state"]) == (12, SLUG, "sent")
    done = reviews.ended(row["review"]["id"])
    assert (done["state"], done["target"]["revision"], done["model"]) == ("complete", head, "opus") and len(reviews.launches) == 1
    (found,) = reviews.findings()
    assert found["pull"] == f"https://github.com/{SLUG}/pull/12"
    day = auto_view(reviews)["today"]
    assert (day["reviews"], day["bugs"], day["unknown"]) == (1, 1, 0)


def test_a_bug_that_is_saved_later_has_its_pull_request_too(reviews: Reviews) -> None:
    _, _, offer = on_a_pull_request(reviews)
    reviews.shared_memory(False)
    done = reviews.ended(reviews.start(offer["pulls"][0]["target"])["id"])
    assert done["saves"][0]["state"] == "unsaved"
    reviews.shared_memory(True)
    reviews.open()
    assert reviews.act(action="retry_save", id=done["id"])[0] == 200
    assert reviews.findings()[0]["pull"] == f"https://github.com/{SLUG}/pull/12"


# ── Codex ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_codex_session_is_offered_and_reviewed_like_any_other(reviews: Reviews, monkeypatch) -> None:
    root = reviews.root
    codex = Codex(reviews, NAME)  # type: ignore[arg-type]
    registry = ProfileRegistry([Profile("cx", "CX", "codex", str(codex.home), False)], "cx", home=root, source="file")
    records = SessionRecordStore(root / "codex-records.json")
    rack, httpd = build_rack(root, monkeypatch, records=records, review_setup=lambda: reviews.setup(), profiles=registry)
    reviews.live[NAME]["profile"] = "cx"
    monkeypatch.setattr(main_module, "list_tmux_sessions", lambda: copy.deepcopy(reviews.live))
    before, reviews.rack = reviews.rack, rack
    try:
        rack.switches.save({"set": {ADVERSARIAL_REVIEW: True}})
        rack.call("GET", "/snapshot")
        hook = {"session_id": codex.conversation, "transcript_path": str(codex.rollout), "cwd": str(reviews.repo)}
        turn = codex.ask("Write line twenty")
        for event, more in (("UserPromptSubmit", {"prompt": "Write line twenty"}), ("Stop", {})):
            if event == "Stop":
                codex.patch(src__rename_dot_ts=CHANGED)
                codex.commit()
                codex.say("Done.")
            path = f"/hook?event={event}&session={NAME}"
            assert rack.call("POST", path, {**hook, **more, "turn_id": turn}, pane=PANE)[0].status == 200
        target = reviews.target()
        assert (target["conversation"], target["turn"]) == (codex.conversation, turn)
        assert target["revision"] == git(reviews.repo, "rev-parse", "HEAD")
        review = reviews.ended(reviews.start(target)["id"])
        assert (review["state"], review["freshness"]["state"]) == ("complete", "current") and len(reviews.launches) == 1
    finally:
        reviews.rack = before
        rack.handler.reviews.stop()
        httpd.shutdown()
        httpd.server_close()


# ── One press ─────────────────────────────────────────────────────────────────────────────────────────────────


def test_one_press_is_one_report_and_its_defects_are_findings(reviews: Reviews) -> None:
    agent = reviews.turn()
    target = reviews.target()
    assert target["conversation"] == agent.conversation and target["revision"] == git(reviews.repo, "rev-parse", "HEAD")
    first = reviews.start(target)
    assert (first["state"], first["label"], first["attempt"], first["sent_at"]) == ("reserved", NAME, 1, None)
    review = reviews.ended(first["id"])
    assert (review["state"], review["reason"], review["counts"]["defects"]) == ("complete", None, 1)
    assert review["usage"]["model"] == "claude-opus-5-6" and review["freshness"]["state"] == "current"
    assert len(reviews.launches) == 1

    status, detail = reviews.ask("GET", f"/reviews?id={first['id']}")
    assert status == 200 and detail["review"] == review and detail["report"]["target"] == target
    (finding,) = reviews.findings()
    assert finding["author"] == {"kind": "reviewer", "audit_id": first["id"], "name": "Reviewer (opus)"}
    assert finding["source"] == {"lineage": A, "label": NAME}, "the audited session is beside its reviewer, never merged"
    assert (finding["turn"], finding["revision"], finding["state"]) == (target["turn"], target["revision"], "open")
    assert finding["submission_id"] == f"{first['id']}.concern-1"
    assert review["saves"] == [{"concern": "concern-1", "state": "saved", "finding": finding["id"], "rev": 1}]
    assert reviews.offer()["latest"] == first["id"]
    assert reviews.ask("GET", f"/reviews?lineage={A}")[1] == {"reviews": [review], "next_before": None}
    assert reviews.ask("GET", f"/reviews?lineage={B}")[1] == {"reviews": [], "next_before": None}


def test_many_presses_at_once_start_one_reviewer(reviews: Reviews) -> None:
    reviews.turn()
    target, replies = reviews.target(), []
    gate = threading.Barrier(6)

    def press() -> None:
        gate.wait()
        replies.append(reviews.act(action="start", target=target, model="opus"))

    threads = [threading.Thread(target=press) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert [status for status, _ in replies] == [200] * 6
    assert sum(reply["started"] for _, reply in replies) == 1
    (audit,) = {reply["review"]["id"] for _, reply in replies}
    assert reviews.ended(audit)["state"] == "complete"
    assert len(reviews.launches) == 1 and len(reviews.findings()) == 1


def test_a_start_whose_answer_was_lost_finds_its_audit_even_after_the_work_moved(reviews: Reviews) -> None:
    agent = reviews.turn()
    target = reviews.target()
    review = reviews.ended(reviews.start(target)["id"])
    reviews.turn("line 20, again", agent=agent)
    reviews.setup = lambda: ReviewSetup(client=None)
    status, reply = reviews.act(action="start", target=target, model="haiku")
    assert (status, reply["started"], reply["review"]["id"]) == (200, False, review["id"])
    assert len(reviews.launches) == 1


def test_a_clean_report_leaves_every_decision_as_it_was(reviews: Reviews) -> None:
    agent = reviews.turn()
    reviews.reviewed()
    finding = reviews.findings()[0]["id"]
    decided = {"action": "dismiss", "id": finding, "if_rev": 1, "reason": "Not ours"}
    assert reviews.ask("POST", "/findings/action", decided, headers=OPERATOR)[0] == 200
    before = reviews.rows(*FINDINGS)
    reviews.finds()
    reviews.turn("line XX", agent=agent)
    review = reviews.reviewed()
    assert (review["state"], review["counts"]["defects"], review["saves"]) == ("complete", 0, [])
    assert reviews.rows(*FINDINGS) == before


# ── Who may ask, and what for ─────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("wrong", [EVIL, {"Host": "rebound.example"}, {"Origin": "http://127.0.0.1:9999"}])
def test_another_site_reaches_no_route(reviews: Reviews, wrong: dict) -> None:
    reviews.turn()
    target = reviews.target()
    for path in READS:
        assert reviews.ask("GET", path, headers=wrong)[0] == 403, path
    assert reviews.act({**OPERATOR, **wrong}, action="start", target=target, model="opus")[0] == 403
    assert reviews.rows(*AUDITS) == [] and reviews.launches == []


def test_a_browser_that_names_no_origin_reads_nothing(reviews: Reviews) -> None:
    """An `<img>` of another site: it could not read the answer, but it could make the bridge work."""
    for path in READS:
        assert reviews.ask("GET", path, headers={"Sec-Fetch-Site": "cross-site"})[0] == 403, path


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": PAGE},
        {SECRET_HEADER: "s" * 43},
        {"Origin": PAGE, SECRET_HEADER: "t" * 43},
        {"Origin": PAGE, SECRET_HEADER: ""},
    ],
    ids=["nothing", "no secret", "no browser origin", "another launch's secret", "an empty secret"],
)
def test_an_action_without_the_operators_proof_changes_nothing(reviews: Reviews, headers: dict) -> None:
    reviews.turn()
    target = reviews.target()
    reviews.shared_memory(False)
    audit = reviews.reviewed()["id"]
    before = reviews.rows(*AUDITS)
    for body in (
        {"action": "start", "target": target, "model": "opus"},
        {"action": "rerun", "id": audit, "model": "opus"},
        {"action": "cancel", "id": audit},
        {"action": "retry_save", "id": audit},
    ):
        for pane in (None, PANE):  # being the audited session is no proof either
            status, reply = reviews.ask("POST", REVIEWS_ACTION_ROUTE, body, headers=headers, pane=pane)
            assert (status, reply["code"]) == (403, "not_operator"), body["action"]
    assert reviews.rows(*AUDITS) == before and len(reviews.launches) == 1


def test_only_the_action_routes_preflight_allows_the_secret(reviews: Reviews) -> None:
    def allowed(path: str, origin: str) -> tuple[int, str | None]:
        response, _ = reviews.rack.call("OPTIONS", path, headers={"Origin": origin, "Access-Control-Request-Method": "POST"})
        return response.status, response.getheader("Access-Control-Allow-Headers")

    assert allowed(REVIEWS_ACTION_ROUTE, PAGE) == (204, f"Content-Type, {SECRET_HEADER}")
    for path in (*(path.split("?")[0] for path in READS), f"{REVIEWS_ACTION_ROUTE}/x"):
        assert allowed(path, PAGE) == (204, "Content-Type"), path
    assert allowed(REVIEWS_ACTION_ROUTE, EVIL["Origin"]) == (403, None)


@pytest.mark.parametrize("case", FIXTURE["invalid_requests"], ids=lambda case: case["why"])
def test_what_the_wire_refuses_is_a_400_that_stores_nothing(reviews: Reviews, case: dict) -> None:
    status, reply = reviews.act(**case["request"])
    assert (status, reply["code"]) == (400, "invalid")
    assert reviews.rows(*AUDITS) == []


def test_a_body_that_is_no_small_object_is_refused(reviews: Reviews) -> None:
    for raw in ('{"action": "cancel"}' + " " * REVIEW_BODY_MAX_BYTES, "{nope", "[]", '"start"'):
        assert reviews.ask("POST", REVIEWS_ACTION_ROUTE, raw=raw, headers=OPERATOR)[0] == 400


@pytest.mark.parametrize(
    "query",
    ["/reviews?id=f-1", "/reviews?limit=0", "/reviews?limit=101", "/reviews?before=x", f"/reviews?id={MISSING}&limit=1",
     "/reviews?lineage=rs-dev-a", "/reviews?limit=1&limit=2", "/reviews?state=complete", "/reviews/status", "/reviews/offer",
     "/reviews/offer?lineage=rs-dev-a", f"/reviews/offer?lineage={A}&session=rs-dev-b"],
)  # fmt: skip
def test_a_read_that_does_not_parse_is_a_400(reviews: Reviews, query: str) -> None:
    status, reply = reviews.ask("GET", query)
    assert (status, reply["code"]) == (400, "invalid")


def test_what_is_not_there_is_null_on_a_read_and_refused_on_an_action(reviews: Reviews) -> None:
    assert reviews.ask("GET", f"/reviews/status?id={MISSING}") == (200, {"review": None})
    assert reviews.ask("GET", f"/reviews?id={MISSING}") == (200, {"review": None, "report": None})
    for body in ({"action": "cancel"}, {"action": "retry_save"}, {"action": "rerun", "model": "opus"}):
        status, reply = reviews.act(id=MISSING, **body)
        assert (status, reply["code"]) == (422, "unknown_review")
    status, reply = reviews.ask("GET", f"/reviews/offer?lineage={B[:-1]}c")
    assert (status, reply["code"]) == (422, "unknown_session")


def test_a_forged_target_is_refused_with_what_is_there(reviews: Reviews) -> None:
    reviews.turn()
    target = reviews.target()
    for change, code in (
        ({"turn": "turn-of-another"}, "stale_target"),
        ({"revision": "d" * 40}, "stale_target"),
        ({"conversation": SESSION}, "stale_target"),
        ({"lineage": "f0f0f0f0-0000-4000-8000-00000000000f"}, "unknown_session"),
    ):
        status, reply = reviews.act(action="start", target={**target, **change}, model="opus")
        assert reply["code"] == code and status == (409 if code == "stale_target" else 422), change
        assert reply.get("offer", {}).get("target") == (target if status == 409 else None)
    assert reviews.rows(*AUDITS) == [] and reviews.launches == []


def test_a_turn_that_runs_is_not_reviewed(reviews: Reviews) -> None:
    agent = reviews.turn()
    target = reviews.target()
    agent.ask("One more thing")
    reviews.hook("UserPromptSubmit", agent, prompt="One more thing")
    busy = {"state": "none", "reason": "busy"}
    assert reviews.offer() == busy
    status, reply = reviews.act(action="start", target=target, model="opus")
    assert (status, reply["code"], reply["offer"]) == (409, "not_finished", busy)
    assert reviews.rows(*AUDITS) == []


def test_a_bridge_with_no_rack_database_answers_503(bare: Rack) -> None:  # noqa: F811 — the fixture imported above
    assert bare.handler.reviews is None
    for path in READS:
        assert bare.call("GET", path)[0].status == 503
    assert bare.call("POST", REVIEWS_ACTION_ROUTE, {})[0].status == 503


# ── No safe reviewer ──────────────────────────────────────────────────────────────────────────────────────────


class NoSandbox:
    def available(self) -> bool:
        return False


@pytest.mark.parametrize(
    ("reason", "changed"),
    [
        ("platform", {"isolation": NoSandbox()}),
        ("client_version", {"client": None}),
        ("no_login", {"login": None}),
        ("login_refused", {"login": None, "login_refused": True}),
        ("plan_unknown", {"usage": lambda _account: None}),
        ("canary_failed", {"canary": lambda _isolation: False}),
    ],
)
def test_with_no_safe_reviewer_nothing_starts(reviews: Reviews, reason: str, changed: dict) -> None:
    reviews.turn()
    target = reviews.target()
    reviews.setup = lambda: reviews.bench.setup(**changed)
    assert reviews.ask("GET", "/reviews/capability") == (200, {"state": "unavailable", "reason": reason})
    status, reply = reviews.act(action="start", target=target, model="opus")
    assert (status, reply) == (503, {"ok": False, "code": "unavailable", "error": UNAVAILABLE[reason], "reason": reason})
    assert reviews.rows(*AUDITS) == [] and reviews.launches == []


def test_a_bridge_given_no_setup_can_review_nothing(tmp_path: Path, monkeypatch) -> None:
    rack, httpd = build_rack(tmp_path, monkeypatch)
    try:
        assert json.loads(rack.call("GET", "/reviews/capability")[1])["state"] == "unavailable"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_a_page_that_polls_runs_one_canary_and_a_press_runs_its_own(reviews: Reviews) -> None:
    ran: list[int] = []

    def canary(_isolation: object) -> bool:
        ran.append(1)
        return len(ran) < 3

    reviews.turn()
    target = reviews.target()
    reviews.setup = lambda: reviews.bench.setup(canary=canary)
    assert {reviews.ask("GET", "/reviews/capability")[1]["state"] for _ in range(5)} == {"available"}
    assert len(ran) == 1
    review = reviews.ended(reviews.start(target)["id"])  # the press asks, and so does the launch: that one fails
    assert (review["state"], review["reason"], review["sent_at"], len(ran)) == ("incomplete", "canary_failed", None, 3)
    assert reviews.launches == [] and review["usage"] is None


# ── Off, and no login ─────────────────────────────────────────────────────────────────────────────────────────
# What a rack of a stranger is, and each half of the two yeses alone. The login is read as a real bridge reads it; only the
# client, its sandbox and the canary are this file's.


@pytest.fixture
def real(reviews: Reviews, monkeypatch) -> Reviews:
    """A finished turn on a rack whose login is the file's, in a shell that holds a paid key and every other login."""
    for name in SHED_ENV:
        monkeypatch.setenv(name, "sk-" + "ant-api03-" + "invented" * 4)
    reviews.turn()
    usage = UsageLimitsStore()
    usage.set(windows(12.0, 5.0), "a")
    reviews.usage = usage

    def setup() -> ReviewSetup:
        found = main_module.bridge_review_setup(None, reviews.bench.plans, usage.highest)
        return replace(found, client=str(reviews.bench.client), isolation=Unheld(), canary=lambda _isolation: True)

    reviews.setup = setup
    return reviews


def windows(five_hour: float, seven_day: float) -> dict:
    now = time.time()
    return {
        "five_hour": {"used_percentage": five_hour, "resets_at": now + 9_000},
        "seven_day": {"used_percentage": seven_day, "resets_at": now + 90_000},
    }


@pytest.mark.parametrize(
    ("reading", "reason"),
    [
        (None, "plan_unknown"),
        ("stale", "plan_unknown"),
        ((98.0, 5.0), "plan_window"),
        ((12.0, 99.0), "plan_window"),
        ((12.0, 5.0), None),
    ],
    ids=["no reading", "stale", "full now", "full this week", "fresh and low"],
)
def test_a_bridge_that_just_started_sends_only_with_a_fresh_reading_of_the_plan(real: Reviews, reading, reason) -> None:
    """Its ledger is empty, so what the rack's sessions reported is all there is."""
    write_login(ReviewLogin("a", TOKEN))
    assert real.bench.plans.get("a") is None
    ago = [time.time() - 3_700]
    real.usage._highest.clear()
    if reading == "stale":
        real.usage._clock = lambda: ago[0]
        real.usage.set(windows(12.5, 5.0), "a")
        real.usage._clock = time.time
    elif reading is not None:
        real.usage.set(windows(*reading), "a")
    status, reply = real.act(action="start", target=real.target(), model="opus")
    if reason is None:
        assert status == 200 and real.ended(reply["review"]["id"])["state"] == "complete" and len(real.launches) == 1
        return
    assert (status, reply["code"], reply["reason"]) == (503, "unavailable", reason) and real.launches == []
    assert real.rows(*AUDITS) == []


def switch(reviews: Reviews, on: bool) -> None:
    response, _ = reviews.rack.call("POST", "/features", {"set": {ADVERSARIAL_REVIEW: on}}, headers=OPERATOR)
    assert response.status == 200


@pytest.mark.parametrize(
    ("on", "token", "reason"),
    [(False, False, "off"), (True, False, "no_login"), (False, True, "off"), (True, True, None)],
    ids=["a new rack", "the switch alone", "the login alone", "both"],
)
def test_only_the_switch_and_a_login_together_can_send(real: Reviews, on: bool, token: bool, reason: str | None) -> None:
    target = real.target()
    if token:
        write_login(ReviewLogin("a", TOKEN))
    switch(real, on)
    capability = real.ask("GET", "/reviews/capability")[1]
    status, reply = real.act(action="start", target=target, model="opus")
    if reason is None:
        assert (capability["state"], status) == ("available", 200)
        assert real.ended(reply["review"]["id"])["state"] == "complete" and len(real.launches) == 1
        return
    assert capability == {"state": "unavailable", "reason": reason}
    assert (status, reply["code"], reply["reason"]) == (503, "unavailable", reason)
    assert real.rows(*AUDITS) == [] and real.launches == []


def test_a_new_rack_starts_with_reviews_off(tmp_path: Path, monkeypatch) -> None:
    rack, httpd = build_rack(tmp_path, monkeypatch)
    try:
        assert not rack.switches.on(ADVERSARIAL_REVIEW)
        assert json.loads(rack.call("GET", "/reviews/capability")[1]) == {"state": "unavailable", "reason": "off"}
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_off_every_route_refuses_before_any_work_and_what_is_stored_stays(reviews: Reviews) -> None:
    reviews.turn()
    audit, target = reviews.reviewed()["id"], reviews.target()
    before, report = reviews.rows(*AUDITS), reviews.ask("GET", f"/reviews?id={audit}")[1]["report"]
    switch(reviews, False)

    def touched() -> ReviewSetup:
        raise AssertionError("off, so nobody looks for a client or a login")

    reviews.setup = touched
    refused = {"ok": False, "code": "unavailable", "error": UNAVAILABLE["off"], "reason": "off"}
    for path in READS:
        if path not in ("/reviews/capability", REVIEWS_AUTO_ROUTE):  # both say that it is off, and the second what was done
            assert reviews.ask("GET", path) == (503, refused), path
    for body in ({"action": "start", "target": target}, {"action": "rerun", "id": audit}, {"action": "retry_save", "id": audit}):
        assert reviews.act(model="opus", **body) == (503, refused)
    assert reviews.rows(*AUDITS) == before and len(reviews.launches) == 1
    reviews.setup = reviews.bench.setup
    switch(reviews, True)
    assert reviews.ask("GET", f"/reviews?id={audit}")[1]["report"] == report


def test_switching_off_cancels_the_review_that_runs(reviews: Reviews) -> None:
    reviews.turn()
    audit = reviews.running()
    switch(reviews, False)
    assert reviews.service.wait(WAIT), "the client is gone, though nobody let it go"
    review = reviews.store.status(audit)
    assert review is not None and review.reason == "cancelled" and reviews.store.detail(audit).report is None


def test_another_switch_leaves_a_review_alone(reviews: Reviews) -> None:
    reviews.turn()
    audit = reviews.running()
    assert reviews.rack.call("POST", "/features", {"set": {SHARED_MEMORY: False}}, headers=OPERATOR)[0].status == 200
    reviews.hold(False)
    assert reviews.ended(audit)["state"] == "complete"


@pytest.mark.parametrize("moment", ["the canary", "the last look at the work"])
def test_a_switch_that_goes_off_during_the_checks_sends_nothing(reviews: Reviews, monkeypatch, moment: str) -> None:
    """The press passed, and the operator thought better of it. The file alone is written here, so the last reading before
    the client starts is what is tested, and not the cancel that comes with the page's switch."""
    reviews.turn()
    target, ran = reviews.target(), []

    def off() -> None:
        reviews.rack.switches.save({"set": {ADVERSARIAL_REVIEW: False}})

    def canary(_isolation: object) -> bool:
        ran.append(1)
        if moment == "the canary" and len(ran) == 2:  # the launch's own
            off()
        return True

    real_look = review_service.check_freshness

    def look(*args: object) -> dict:
        if moment != "the canary":
            off()
        return real_look(*args)  # type: ignore[arg-type]

    monkeypatch.setattr(review_service, "check_freshness", look)
    reviews.setup = lambda: reviews.bench.setup(canary=canary)
    audit = reviews.start(target)["id"]
    assert reviews.service.wait(WAIT)
    review = reviews.store.status(audit)
    assert review is not None and (review.reason, review.sent_at, reviews.launches) == ("off", None, [])


def test_the_token_reaches_the_client_and_nothing_that_can_be_read(real: Reviews, capfd) -> None:
    write_login(ReviewLogin("a", TOKEN))
    seen = real.bench.tmp_path / "seen"
    script = real.bench.client.read_text(encoding="utf-8")
    note = f"open({str(seen)!r}, 'w').write(os.environ['CLAUDE_CODE_OAUTH_TOKEN'])\n"
    real.bench.client.write_text(
        script.replace("packet = json.loads(raw)\n", f"packet = json.loads(raw)\n{note}"), encoding="utf-8"
    )
    audit = real.reviewed()["id"]
    assert seen.read_text() == TOKEN, "the file's, not the shell's"
    real.bench.does(f"sys.stderr.write({TOKEN!r})\nout({TOKEN!r})\nsys.exit(1)")  # a client that prints it
    again = real.act(action="rerun", id=audit, model="opus")[1]["review"]["id"]
    assert real.ended(again)["reason"] == "client_error"
    paths = (
        *READS,
        f"/reviews?id={audit}",
        f"/reviews?id={again}",
        "/snapshot",
        "/features",
        "/doctor",
        "/activity",
        "/findings",
    )
    answers = "".join(real.rack.call("GET", path)[1].decode() for path in paths)
    assert "adversarial review" in answers and "invented" not in answers + "".join(capfd.readouterr())
    assert "invented" not in json.dumps(real.rows(*AUDITS, *FINDINGS))


# ── The session closes, or its work moves ─────────────────────────────────────────────────────────────────────


def test_a_session_that_closes_meanwhile_still_gets_its_report(reviews: Reviews) -> None:
    reviews.turn()
    audit = reviews.running()
    del reviews.live[NAME]
    reviews.hold(False)
    review = reviews.ended(audit)
    assert (review["state"], review["freshness"]["state"], review["saves"][0]["state"]) == ("complete", "unknown", "saved")
    assert reviews.ask("GET", f"/reviews?id={audit}")[1]["report"]["concerns"]
    assert reviews.findings()[0]["source"] == {"lineage": A, "label": NAME}
    status, reply = reviews.act(action="rerun", id=audit, model="opus")
    assert (status, reply["code"]) == (422, "unknown_session")


def test_work_that_moved_since_the_offer_is_offered_again_and_not_reviewed(reviews: Reviews) -> None:
    agent = reviews.turn()
    target = reviews.target()
    reviews.turn("line XX", agent=agent)
    status, reply = reviews.act(action="start", target=target, model="opus")
    assert (status, reply["code"]) == (409, "stale_target")
    assert reply["offer"] == reviews.offer() and reply["offer"]["target"]["revision"] != target["revision"]
    assert reviews.rows(*AUDITS) == []


def test_work_that_moves_between_the_press_and_the_launch_is_not_sent(reviews: Reviews) -> None:
    agent = reviews.turn()
    target, ran = reviews.target(), []

    def canary(_isolation: object) -> bool:
        ran.append(1)
        if len(ran) == 2:  # the launch's own
            reviews.turn("line XX", agent=agent)
        return True

    reviews.setup = lambda: reviews.bench.setup(canary=canary)
    review = reviews.ended(reviews.start(target)["id"])
    assert (review["state"], review["reason"], review["sent_at"]) == ("incomplete", "evidence_changed", None)
    assert reviews.launches == [] and review["target"] == target


@pytest.mark.parametrize("apart", [None, 0, 1], ids=["as they come", "in one second", "in the next second"])
def test_a_report_on_work_that_moved_stays_about_its_own_revision(reviews: Reviews, apart: int | None) -> None:
    at = None if apart is None else math.ceil(time.time()) + 0.4
    agent = reviews.turn(at=at)
    reviews.hold()
    first = reviews.start()
    reviews.until(first["id"], "running")
    reviews.turn("line XX", agent=agent, at=None if at is None or apart is None else at + apart)
    reviews.hold(False)
    review = reviews.ended(first["id"])
    now = git(reviews.repo, "rev-parse", "HEAD")
    assert (review["state"], review["target"]) == ("complete", first["target"])
    assert review["freshness"] == {**review["freshness"], "state": "stale", "moved": "revision", "now": now}
    assert reviews.findings()[0]["revision"] == first["target"]["revision"] != now
    status, reply = reviews.act(action="rerun", id=first["id"], model="opus")
    assert (status, reply["code"], reply["offer"]["target"]["revision"]) == (409, "stale_target", now)
    second = reviews.reviewed()
    assert (second["attempt"], second["target"]["revision"]) == (1, now)
    assert reviews.status(first["id"]) == review


def test_a_poll_never_reads_the_work_and_a_report_read_does_so_once_a_minute(reviews: Reviews, monkeypatch) -> None:
    agent = reviews.turn()
    audit = reviews.reviewed()["id"]
    reviews.turn("line XX", agent=agent)
    asked: list[float] = []
    real, now = review_service.check_freshness, time.monotonic()
    monkeypatch.setattr(review_service, "check_freshness", lambda *args: (asked.append(1.0), real(*args))[1])
    monkeypatch.setattr(reviews.service, "_clock", lambda: now)
    for _ in range(3):
        assert reviews.status(audit)["freshness"]["state"] == "current"
        reviews.ask("GET", "/reviews")
    assert asked == []
    now += review_service.FRESHNESS_SECONDS + 1
    for _ in range(3):
        assert reviews.ask("GET", f"/reviews?id={audit}")[1]["report"] is not None
    reviews.until_fresh(audit, "stale")
    assert reviews.ask("GET", f"/reviews?id={audit}")[1]["review"]["freshness"]["state"] == "stale"
    assert len(asked) == 1


def test_a_report_does_not_wait_for_a_slow_look_at_the_work(reviews: Reviews, monkeypatch) -> None:
    agent = reviews.turn()
    audit = reviews.reviewed()["id"]
    reviews.turn("line XX", agent=agent)
    looking, go = threading.Event(), threading.Event()
    real = review_service.check_freshness

    def slow(*args):
        looking.set()
        assert go.wait(WAIT)
        return real(*args)

    monkeypatch.setattr(review_service, "check_freshness", slow)
    reviews.service._checked.clear()
    detail = reviews.ask("GET", f"/reviews?id={audit}")[1]
    assert looking.wait(WAIT)
    assert detail["report"] is not None and detail["review"]["freshness"]["state"] == "current"
    assert reviews.status(audit)["freshness"]["state"] == "current", "nor does a poll"
    go.set()
    reviews.until_fresh(audit, "stale")


@pytest.mark.parametrize("lineage", [A, "f0f0f0f0-0000-4000-8000-00000000000f"], ids=["an offer", "a refusal"])
def test_offers_asked_for_at_once_share_one_reading(reviews: Reviews, monkeypatch, lineage: str) -> None:
    reviews.turn()
    alone = reviews.ask("GET", f"/reviews/offer?lineage={lineage}")
    reading, go, answers, read = threading.Event(), threading.Event(), [], []
    real_read, real_wait, waiting = review_service.resolve_target, review_service.Future.result, threading.Semaphore(0)

    def slow(sources, asked, latest):
        read.append(asked)
        reading.set()
        assert go.wait(WAIT)
        return real_read(sources, asked, latest)

    def result(self, timeout=None):
        waiting.release()
        return real_wait(self, timeout)

    monkeypatch.setattr(review_service, "resolve_target", slow)
    monkeypatch.setattr(review_service.Future, "result", result)
    threads = [
        threading.Thread(target=lambda: answers.append(reviews.ask("GET", f"/reviews/offer?lineage={lineage}"))) for _ in range(3)
    ]
    threads[0].start()
    assert reading.wait(WAIT)
    for thread in threads[1:]:
        thread.start()
    for _ in threads[1:]:
        assert waiting.acquire(timeout=WAIT), "it waits for the reading that is out"
    go.set()
    for thread in threads:
        thread.join(WAIT)
    assert (answers, read) == ([alone] * 3, [lineage])
    assert reviews.ask("GET", f"/reviews/offer?lineage={lineage}") == alone and len(read) == 2, "the next one reads again"


def test_a_report_is_read_when_its_freshness_cannot_be(reviews: Reviews, monkeypatch) -> None:
    reviews.turn()
    audit = reviews.reviewed()["id"]

    looked = threading.Event()

    def broken(*_args: object) -> dict:
        looked.set()
        raise RuntimeError("no transcript")

    monkeypatch.setattr(review_service, "check_freshness", broken)
    reviews.service._checked.clear()
    detail = reviews.ask("GET", f"/reviews?id={audit}")[1]
    assert detail["report"] is not None and looked.wait(WAIT)
    assert reviews.status(audit)["freshness"]["state"] == "current"


# ── Cancel, stop, and what comes late ─────────────────────────────────────────────────────────────────────────


def test_a_cancel_ends_the_client_and_the_attempt(reviews: Reviews) -> None:
    reviews.turn()
    audit = reviews.running()
    status, reply = reviews.act(action="cancel", id=audit)
    assert (status, reply["started"], reply["review"]["reason"]) == (200, False, "cancelled")
    assert reviews.service.wait(WAIT), "the client is gone, though nobody let it go"
    assert reviews.status(audit) == reply["review"] and reviews.findings() == []
    assert reviews.act(action="cancel", id=audit)[1]["review"] == reply["review"]
    reviews.hold(False)
    status, again = reviews.act(action="rerun", id=audit, model="sonnet")
    assert (again["started"], again["review"]["attempt"], again["review"]["rerun_of"]) == (True, 2, audit)
    assert reviews.act(action="rerun", id=audit, model="sonnet")[1]["review"]["id"] == again["review"]["id"]
    assert reviews.ended(again["review"]["id"])["state"] == "complete"
    assert reviews.status(audit) == reply["review"] and len(reviews.launches) == 2


def test_an_answer_that_comes_after_a_cancel_is_dropped_whole(reviews: Reviews, monkeypatch) -> None:
    """A reviewer that does not hear the cancel, and answers with a good report."""
    sent, go = threading.Event(), threading.Event()
    real = review_service.run_review

    def deaf(packet, model, setup, *, session_id, on_sending, cancel) -> ReviewRun:
        run = real(packet, model, setup, session_id=session_id, on_sending=on_sending)
        sent.set()
        assert go.wait(WAIT)
        assert cancel.is_set() and run.report is not None
        return run

    monkeypatch.setattr(review_service, "run_review", deaf)
    reviews.turn()
    audit = reviews.start()["id"]
    assert sent.wait(WAIT)
    cancelled = reviews.act(action="cancel", id=audit)[1]["review"]
    go.set()
    assert reviews.service.wait(WAIT)
    assert reviews.status(audit) == cancelled and cancelled["counts"] is None
    assert reviews.ask("GET", f"/reviews?id={audit}")[1]["report"] is None
    assert reviews.findings() == []


def test_a_cancel_before_the_send_sends_nothing(reviews: Reviews) -> None:
    reviews.turn()
    target, ran, there = reviews.target(), [], threading.Event()
    go = threading.Event()

    def canary(_isolation: object) -> bool:
        ran.append(1)
        if len(ran) == 2:
            there.set()
            assert go.wait(WAIT)
        return True

    reviews.setup = lambda: reviews.bench.setup(canary=canary)
    audit = reviews.start(target)["id"]
    assert there.wait(WAIT)
    review = reviews.act(action="cancel", id=audit)[1]["review"]
    go.set()
    assert reviews.ended(audit) == review
    assert (review["reason"], review["sent_at"], reviews.launches) == ("cancelled", None, [])


@pytest.mark.parametrize(("sent", "reason"), [(False, "interrupted"), (True, "client_error")])
def test_a_fault_of_ours_still_ends_the_attempt_with_a_reason(reviews: Reviews, monkeypatch, sent: bool, reason: str) -> None:
    def broken(*_args: object, on_sending, **_more: object) -> ReviewRun:
        if sent:
            on_sending()
        raise RuntimeError("a bug")

    monkeypatch.setattr(review_service, "run_review", broken)
    reviews.turn()
    review = reviews.reviewed()
    assert (review["state"], review["reason"], review["sent_at"] is not None) == ("incomplete", reason, sent)


def test_a_report_without_its_usage_is_not_a_report(reviews: Reviews, monkeypatch) -> None:
    real = review_service.run_review

    def silent(*args: object, **more: object) -> ReviewRun:
        run = real(*args, **more)  # type: ignore[arg-type]
        return ReviewRun(run.state, run.reason, run.sent, None, run.report, run.counts)

    monkeypatch.setattr(review_service, "run_review", silent)
    reviews.turn()
    review = reviews.reviewed()
    assert (review["reason"], review["counts"], review["usage"]) == ("client_error", None, None)
    assert reviews.findings() == []


def test_a_bridge_that_stops_ends_its_reviewers_and_starts_no_other(reviews: Reviews) -> None:
    reviews.turn()
    audit = reviews.running()
    reviews.service.stop()
    assert reviews.service.wait(0), "the client is gone"
    assert reviews.status(audit)["reason"] == "interrupted"
    review = reviews.act(action="rerun", id=audit, model="opus")[1]["review"]
    assert (review["attempt"], review["reason"], review["sent_at"]) == (2, "interrupted", None)
    assert len(reviews.launches) == 1


def locked(*_args: object, **_more: object) -> None:
    raise sqlite3.OperationalError("database is locked")


def test_a_report_outlasts_a_store_that_cannot_be_written_for_a_moment(reviews: Reviews, monkeypatch) -> None:
    real, tries = ReviewStore.finish, []

    def finish(self, audit_id, end):
        tries.append(end)
        return locked() if len(tries) < 3 else real(self, audit_id, end)

    monkeypatch.setattr(ReviewStore, "finish", finish)
    monkeypatch.setattr(review_service, "END_AGAIN_SECONDS", (0.0, 0.0))
    reviews.turn()
    review = reviews.reviewed()
    assert (review["state"], review["saves"][0]["state"], len(tries)) == ("complete", "saved", 3)
    assert len(reviews.launches) == 1


def test_a_store_that_stays_unwritable_leaves_the_attempt_for_the_next_start(reviews: Reviews, monkeypatch) -> None:
    reviews.turn()
    audit = reviews.running()
    with monkeypatch.context() as broken:
        broken.setattr(ReviewStore, "finish", locked)
        reviews.service.stop()  # says nothing of a store it cannot write, and still ends the client
        assert reviews.service.wait(WAIT)
    assert reviews.status(audit)["state"] == "running"
    reviews.open()
    assert reviews.service.recover() == 1
    assert reviews.status(audit)["reason"] == "interrupted" and len(reviews.launches) == 1


def test_an_attempt_that_cannot_be_handed_over_is_ended(reviews: Reviews, monkeypatch) -> None:
    reviews.turn()
    target = reviews.target()
    with monkeypatch.context() as broken:
        broken.setattr(ReviewStore, "pin", locked)
        status, reply = reviews.act(action="start", target=target, model="opus")
    assert status == 500 and "code" not in reply
    (review,) = reviews.ask("GET", "/reviews")[1]["reviews"]
    assert (review["state"], review["reason"], reviews.launches) == ("incomplete", "interrupted", [])


def test_a_cancel_that_lands_before_the_evidence_is_named_starts_nothing(reviews: Reviews, monkeypatch) -> None:
    real = ReviewStore.pin

    def pin(self, audit_id, digest, **more):
        self.cancel(audit_id)
        return real(self, audit_id, digest, **more)

    monkeypatch.setattr(ReviewStore, "pin", pin)
    reviews.turn()
    review = reviews.start()
    assert (review["reason"], review["evidence_digest"], reviews.launches) == ("cancelled", None, [])


def test_two_presses_that_both_saw_no_audit_still_make_one(reviews: Reviews, monkeypatch) -> None:
    reviews.turn()
    target = reviews.target()
    monkeypatch.setattr(ReviewStore, "latest", lambda *_args: None)
    first = reviews.start(target)
    status, reply = reviews.act(action="start", target=target, model="opus")
    assert (status, reply["started"], reply["review"]["id"]) == (200, False, first["id"])
    reviews.ended(first["id"])
    assert len(reviews.launches) == 1


def test_a_cancel_that_lands_during_the_last_look_starts_no_client(reviews: Reviews, monkeypatch) -> None:
    real = review_service.check_freshness

    def look(sources, target, digest):
        (open_now,) = reviews.store.history(target["lineage"]).reviews
        reviews.store.cancel(open_now.id)
        return real(sources, target, digest)

    monkeypatch.setattr(review_service, "check_freshness", look)
    reviews.turn()
    review = reviews.reviewed()
    assert (review["reason"], review["sent_at"], reviews.launches) == ("cancelled", None, [])


def test_a_session_that_closes_during_the_press_stores_nothing(reviews: Reviews, monkeypatch) -> None:
    real = review_service.collect_evidence

    def collect(*args):
        pinned = real(*args)
        del reviews.live[NAME]
        return pinned

    reviews.turn()
    target = reviews.target()
    monkeypatch.setattr(review_service, "collect_evidence", collect)
    status, reply = reviews.act(action="start", target=target, model="opus")
    assert (status, reply["code"], reviews.rows(*AUDITS)) == (422, "unknown_session", [])


def test_a_starting_bridge_ends_what_was_open_and_stops_its_reviews_with_it(reviews: Reviews, monkeypatch, capsys) -> None:
    at_exit: list = []
    monkeypatch.setattr(main_module.atexit, "register", at_exit.append)
    reviews.turn()
    audit = reviews.store.reserve(reviews.target(), label=NAME, model="opus").review.id
    main_module.open_reviews(reviews.service)
    assert "1 interrupted by the last stop" in capsys.readouterr().out
    assert (reviews.status(audit)["reason"], at_exit) == ("interrupted", [reviews.service.stop])
    main_module.open_reviews(reviews.service)
    assert capsys.readouterr().out == ""
    monkeypatch.setattr(ReviewStore, "recover", locked)
    main_module.open_reviews(reviews.service)  # a bridge starts without them
    assert "could not be recovered (OperationalError)" in capsys.readouterr().err


def test_a_real_bridge_hands_over_only_the_login_the_operator_added(monkeypatch) -> None:
    for name in SHED_ENV:
        monkeypatch.setenv(name, TOKEN)
    plans, no_usage = PlanLedger(), UsageLimitsStore().highest
    setup = main_module.bridge_review_setup(None, plans, no_usage)
    assert (setup.client, setup.login, setup.login_refused, setup.plans) == (None, None, False, plans)
    assert setup.on() is False, "the service puts the switch in"
    write_login(ReviewLogin("a", TOKEN))
    assert main_module.bridge_review_setup(None, plans, no_usage).login == ReviewLogin("a", TOKEN)
    login_path().chmod(0o644)
    setup = main_module.bridge_review_setup(None, plans, no_usage)
    assert (setup.login, setup.login_refused) == (None, True)


def test_a_restart_says_what_was_interrupted_and_sends_nothing(reviews: Reviews) -> None:
    """The last bridge died without a word: its attempt is still open in the file."""
    reviews.turn()
    target = reviews.target()
    audit = reviews.store.reserve(target, label=NAME, model="opus").review.id
    reviews.store.pin(audit, "sha256:" + "0" * 64)
    reviews.store.send(audit)
    reviews.open()
    assert (reviews.service.recover(), reviews.service.recover()) == (1, 0)
    review = reviews.status(audit)
    assert (review["reason"], review["usage"], reviews.launches) == ("interrupted", None, [])


# ── The findings ──────────────────────────────────────────────────────────────────────────────────────────────


def test_a_defect_is_submitted_as_the_wire_says() -> None:
    for case in FIXTURE["submissions"]:
        audit = FIXTURE["audits"][case["audit"]]
        concern = next(each for each in audit["report"]["concerns"] if each["id"] == case["concern"])
        if case["submission"] is not None:
            said = finding_submission(audit["review"]["id"], concern, audit["report"]["evidence"])
            assert json.loads(said.canonical()) == case["submission"]


def test_with_the_findings_off_the_report_is_whole_and_a_later_retry_saves_it(reviews: Reviews) -> None:
    reviews.finds("The label is lost", "The board is lost")
    reviews.turn()
    reviews.shared_memory(False)
    review = reviews.reviewed()
    assert review["state"] == "complete"
    off = [{"concern": f"concern-{n}", "state": "unsaved", "reason": "off"} for n in (1, 2)]
    assert review["saves"] == off
    assert len(reviews.ask("GET", f"/reviews?id={review['id']}")[1]["report"]["concerns"]) == 2
    assert reviews.act(action="retry_save", id=review["id"])[1]["review"]["saves"] == off
    reviews.shared_memory(True)
    assert reviews.status(review["id"])["saves"] == off, "nothing retries by itself"
    # The next bridge saves them, with no reviewer it could start.
    reviews.setup = lambda: ReviewSetup(client=None)
    reviews.open()
    assert reviews.service.recover() == 0
    status, reply = reviews.act(action="retry_save", id=review["id"])
    assert (status, reply["started"]) == (200, False)
    assert [save["state"] for save in reply["review"]["saves"]] == ["saved", "saved"]
    assert {each["submission_id"] for each in reviews.findings()} == {f"{review['id']}.concern-{n}" for n in (1, 2)}
    assert reviews.act(action="retry_save", id=review["id"])[1] == reply
    assert len(reviews.launches) == 1 and len(reviews.findings()) == 2


def test_each_defect_has_its_own_fate(reviews: Reviews, monkeypatch) -> None:
    """One lands, one finds the store unreachable, one is refused, and one finds it full."""
    words = ("saved", "unreachable", "refused", "full")
    reviews.finds(*words)
    real = FindingStore.capture

    def capture(self, submission, producer):
        if submission.description == "unreachable":
            raise sqlite3.OperationalError("database is locked")
        if submission.description == "refused":
            raise review_service.FindingRefused("no_writer", "no")
        if submission.description == "full":
            raise review_service.FindingRefused("full", "no room")
        return real(self, submission, producer)

    monkeypatch.setattr(FindingStore, "capture", capture)
    reviews.turn()
    review = reviews.reviewed()
    assert [save.get("reason", save["state"]) for save in review["saves"]] == list(words)
    kept = review["saves"][0]
    monkeypatch.setattr(FindingStore, "capture", real)
    saves = reviews.act(action="retry_save", id=review["id"])[1]["review"]["saves"]
    assert saves[0] == kept and {save["state"] for save in saves} == {"saved"}
    assert len(reviews.findings()) == 4 and len(reviews.launches) == 1


def test_a_save_whose_answer_was_lost_is_found_again_and_not_made_twice(reviews: Reviews, monkeypatch) -> None:
    def lost(*_args: object, **_more: object) -> None:
        raise sqlite3.OperationalError("disk I/O error")

    real = ReviewStore.mark_saved
    monkeypatch.setattr(ReviewStore, "mark_saved", lost)
    reviews.turn()
    review = reviews.reviewed()
    assert review["saves"][0]["reason"] == "not_tried"
    (finding,) = reviews.findings()
    status, reply = reviews.act(action="retry_save", id=review["id"])
    assert status == 500 and "code" not in reply, "not known: the page reads again"
    monkeypatch.setattr(ReviewStore, "mark_saved", real)
    saves = reviews.act(action="retry_save", id=review["id"])[1]["review"]["saves"]
    assert saves == [{"concern": "concern-1", "state": "saved", "finding": finding["id"], "rev": 1}]
    assert len(reviews.findings()) == 1


def test_the_same_defect_again_joins_its_finding_and_reopens_nothing(reviews: Reviews) -> None:
    agent = reviews.turn()
    first = reviews.reviewed()
    finding = first["saves"][0]["finding"]
    decided = {"action": "resolve", "id": finding, "if_rev": 1, "reason": "Fixed"}
    assert reviews.ask("POST", "/findings/action", decided, headers=OPERATOR)[0] == 200
    reviews.finds("the label  is LOST on the second rename", "Another defect")
    reviews.turn("line XX", agent=agent)
    second = reviews.reviewed()
    assert second["saves"][0] == {"concern": "concern-1", "state": "saved", "finding": finding, "rev": 3}
    assert second["saves"][1]["finding"] != finding
    held = {each["id"]: each for each in reviews.findings()}
    assert len(held) == 2 and (held[finding]["state"], held[finding]["repeats"]) == ("resolved", 1)
    assert held[finding]["author"]["audit_id"] == first["id"], "the first report keeps its own observer"


@pytest.mark.parametrize("landed_as_repeat", [False, True])
def test_a_lost_receipt_is_found_whatever_was_known_when_it_was_made(reviews: Reviews, landed_as_repeat: bool) -> None:
    """The save landed when an earlier review had, or had not, saved the same defect. Now it is the other way round."""
    agent = reviews.turn()
    reviews.shared_memory(False)
    first = reviews.reviewed()["id"]
    reviews.turn("line XX", agent=agent)
    second = reviews.reviewed()["id"]
    reviews.shared_memory(True)
    earlier = reviews.act(action="retry_save", id=first)[1]["review"]["saves"][0]["finding"] if landed_as_repeat else None
    detail = reviews.store.detail(second)
    assert detail.review is not None and detail.report is not None
    concern, evidence = detail.report["concerns"][0], detail.report["evidence"]
    receipt = reviews.service._capture(detail.review, concern, evidence, earlier)
    if not landed_as_repeat:
        reviews.act(action="retry_save", id=first)
    for now_known in (None, reviews.status(first)["saves"][0]["finding"]):
        again = reviews.service._capture(detail.review, concern, evidence, now_known)
        assert (again.id, again.rev, again.replayed) == (receipt.id, receipt.rev, True)
    save = reviews.act(action="retry_save", id=second)[1]["review"]["saves"][0]
    assert (save["finding"], save["rev"]) == (receipt.id, receipt.rev)


# ── The reviewer is no session, and its words stay on their route ─────────────────────────────────────────────


def test_a_hook_of_the_reviewer_is_no_sessions(reviews: Reviews) -> None:
    """The client holds no pane. If one of its hooks still named one, it would be told where findings go."""
    agent = reviews.turn()
    reviews.reviewed()
    (conversation,) = reviews.launches
    before = reviews.rack.call("GET", f"/status?session={NAME}")[1]
    for path in ("/hook?event=UserPromptSubmit", f"/hook?event=UserPromptSubmit&session={NAME}"):
        response, text = reviews.rack.call("POST", path, {"session_id": conversation, "prompt": "Review"}, pane=PANE)
        assert response.status == 200 and json.loads(text).keys() == {"ok", "ignored"}
    after = json.loads(reviews.rack.call("GET", f"/status?session={NAME}")[1])
    assert after["state"] == json.loads(before)["state"] == "free"
    assert "ignored" not in reviews.hook("UserPromptSubmit", agent, prompt="Go on")


def test_what_a_review_says_is_served_by_its_own_read_and_by_nothing_else(reviews: Reviews, capfd) -> None:
    canary = "canary-7c40d2"
    reviews.finds(f"{canary} is lost")
    agent = reviews.turn()
    reviews.shared_memory(False)
    review = reviews.reviewed()
    assert canary in json.dumps(reviews.ask("GET", f"/reviews?id={review['id']}")[1])
    refused = [
        reviews.act(action=canary),
        reviews.act(action="cancel", id=canary),
        reviews.act(action="start", target={canary: 1}, model=canary),
        reviews.ask("GET", f"/reviews?id={canary}"),
        reviews.ask("GET", f"/reviews?{canary}=1"),
    ]
    assert all(status == 400 and canary not in json.dumps(reply) for status, reply in refused)
    elsewhere = [
        reviews.act(action="retry_save", id=review["id"]),
        reviews.ask("GET", "/reviews"),
        reviews.ask("GET", f"/reviews/status?id={review['id']}"),
        reviews.ask("GET", f"/reviews/offer?lineage={A}"),
        reviews.hook("UserPromptSubmit", agent, prompt="Go on"),
        *(reviews.rack.call("GET", path)[1].decode() for path in ("/snapshot", "/activity", "/inbox", "/lead/state")),
    ]
    assert all(canary not in str(answer) for answer in elsewhere)
    printed = capfd.readouterr()
    assert canary not in printed.out + printed.err


def test_the_sealed_double_reviews_behind_the_real_routes(reviews: Reviews, monkeypatch) -> None:
    """`scripts/review_double.py`: what a journey on a sealed dev rack controls the reviewer with."""
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    import review_double

    root = reviews.root / "sealed"
    here = root / review_double.FOLDER
    reviews.setup = lambda: review_double.double_setup(root, reviews.bench.plans)
    agent = reviews.turn()
    clean = reviews.reviewed()
    assert (clean["state"], clean["counts"]["defects"], clean["saves"]) == ("complete", 0, [])

    reviews.turn("line XX", agent=agent)
    (first,) = (here / "packets").iterdir()
    (here / "hold").touch()
    audit = reviews.start()["id"]
    deadline = time.monotonic() + WAIT
    while len(packets := list((here / "packets").glob("*.json"))) < 2:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    packet = json.loads(next(path for path in packets if path != first).read_text(encoding="utf-8"))
    read = [packet["evidence"][0]["id"]]
    tasks = [task["id"] for task in packet["tasks"]]
    said = {"kind": "defect", "task": tasks[0], "location": "a", "description": "b", "impact": "c", "example": "d"}
    answer = {
        "coverage": [
            {"task": t, "verdict": "refuted" if t == tasks[0] else "held", "checked": "x", "evidence": read} for t in tasks
        ],
        "concerns": [{**said, "evidence": read, "next_check": "e"}],
    }
    (here / "answer.json").write_text(json.dumps(answer), encoding="utf-8")
    (here / "hold").unlink()
    review = reviews.ended(audit)
    assert (review["counts"]["defects"], review["saves"][0]["state"]) == (1, "saved")

    (here / "unavailable").touch()
    reviews.service._capability = None
    assert reviews.ask("GET", "/reviews/capability")[1] == {"state": "unavailable", "reason": "no_login"}


def test_an_attempt_that_failed_has_no_report_and_no_finding(reviews: Reviews) -> None:
    reviews.bench.prints("not what a client prints")
    reviews.turn()
    review = reviews.reviewed()
    assert (review["state"], review["reason"]) == ("incomplete", "client_error")
    assert reviews.store.finish(review["id"], NoReportEnd("timeout")).changed is False
    assert reviews.findings() == []
