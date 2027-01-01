"""Automatic reviews (auto_reviews.py), pass by pass: how each way of opening a pull request is found and whose it is, what gets a
review, what holds one back, and what the view says. The conversations and the commits are real files, as in
`test_review_evidence.py`. GitHub, the worktree plugin and the reviewer are functions here: no model, no login, no other host. The
wire has its own test, `test_review_auto_wire.py`, and the routes theirs, `test_review_routes.py`."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import datetime, timezone
from typing import cast

import pytest
from test_review_codex import Codex
from test_review_evidence import A, B, BASE, Agent, Rack, git, rack, template  # noqa: F401 — two are fixtures
from test_review_pulls import NEW, SLUG, WAITING, GitHub, branch, created, github, link  # noqa: F401 — one is a fixture

from tldrack import auto_reviews as auto_module
from tldrack import review_service, update
from tldrack.auto_reviews import AutoReviews, AutoReviewStore, key_of, midnight, prose_only
from tldrack.features import AUTO_UPDATE, FeatureSwitches
from tldrack.findings import FindingStore
from tldrack.lead.reviews import Cover
from tldrack.rack_db import RackDb
from tldrack.review_pulls import PullReviews
from tldrack.review_service import ReviewService
from tldrack.review_store import NoReportEnd, ReviewStore
from tldrack.review_wire import REVIEW_AUTO_FEATURE, REVIEW_AUTO_NEEDS, AutoView
from tldrack.reviewer import DEFAULT_REVIEW_MODEL, ReviewRun, ReviewSetup, review_counts, validate_report
from tldrack.transcript import TranscriptTracker

NOON = 1797854400.0  # a day's middle, in the zone the tests run in
USAGE = {"input_tokens": 1000, "output_tokens": 50, "duration_ms": 60_000, "list_usd": 0.25}
CREATE = {"tool_name": "Bash", "tool_input": {"command": "git push -u origin HEAD && gh pr create --fill"}}
MCP = {"tool_name": "mcp__github__create_pull_request", "tool_input": {"title": "A change"}}
CODE = {"src/rename.ts": BASE.replace("line 20\n", "line twenty\n")}


def iso(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).isoformat().replace("+00:00", "Z")


def unanswered(reason: str, usage: dict | None = None) -> ReviewRun:
    return ReviewRun("incomplete", reason, True, usage)


class Lead:
    """What `LeadReviews` says of a worker."""

    def __init__(self) -> None:
        self.workers: dict[tuple[str, str], str] = {}
        self.said: dict[str, Cover] = {}

    def worker_of(self, group: str, name: str) -> str | None:
        return self.workers.get((group, name))

    def covers(self, lineage: str) -> Cover | None:
        return self.said.get(lineage)


class Rig:
    """A rack with automatic reviews on, its clock, and everything they ask."""

    def __init__(self, rack: Rack, github: GitHub, monkeypatch: pytest.MonkeyPatch) -> None:
        self.rack, self.github, self.monkeypatch = rack, github, monkeypatch
        self.now, self.mono = NOON, 1000.0
        self.features = {AUTO_UPDATE: False, REVIEW_AUTO_FEATURE: True, **dict.fromkeys(REVIEW_AUTO_NEEDS, True)}
        self.lead = Lead()
        self.worked: list[dict] = []
        #: Each asking of the plugin that may ask GitHub, of the capability and of the snapshot.
        self.watches, self.readings, self.snapshots = 0, 0, 0
        self.reason: str | None = None
        self.stops: list[dict] = []
        #: What the reviewer got, and how it ends.
        self.packets: list[dict] = []
        self.ends: Callable[[dict], ReviewRun] = self.answers
        #: Called just before the attempt asks whether it may be sent.
        self.before_send: Callable[[], None] = lambda: None
        self.log: list[str] = []
        #: What a plugin is busy with, and the restarts that were let through.
        self.plugin: list[str] = []
        self.restarted = 0
        git(rack.repo, "remote", "add", "origin", f"https://github.com/{SLUG}.git")
        git(rack.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        monkeypatch.setattr(review_service, "run_review", self._review)
        monkeypatch.setattr(review_service, "review_capability", self._capability)
        rows = rack.sources.rows
        self.sources = replace(rack.sources, rows=lambda: self._snapshot(rows))
        self.open()

    def open(self) -> None:
        """A bridge on this rack's file: the first one, or the next after a stop."""
        db = RackDb(self.rack.repo.parent / "rack.sqlite")
        self.updater = update.Updater(
            None, switches=cast(FeatureSwitches, self), monotonic=lambda: self.mono, config_problem=lambda: None
        )
        self.updater.bind(
            stale=lambda: False,
            preflight=lambda _always: (False, None, None),
            busy=lambda: [*self.plugin, *self.service.busy_reasons()],
            restart=self._restart,
        )
        pulls = PullReviews(self.sources, self.github, known=lambda row: self.auto.known(row))
        self.service = ReviewService(
            ReviewStore(db, clock=lambda: self.now),
            self.sources,
            lambda: ReviewSetup(None),
            FindingStore(db),
            on=lambda: self.features["adversarial_review"],
            findings_on=lambda: self.features["shared_memory"],
            pulls=pulls,
            leaving=self.updater.leaving,
        )
        self.store = AutoReviewStore(db, clock=lambda: self.now)
        self.auto = AutoReviews(
            self.store,
            self.service,
            self.sources,
            pulls,
            self.features.__getitem__,
            worked=self._worked,
            lead=lambda: self.lead,
            restart_held=self.updater.restart_held,
            log=self.log.append,
            monotonic=lambda: self.mono,
        )
        self.service.ended = self.auto.review_ended
        self.service.recover()
        self.auto.recover()
        self.auto.switched()

    def on(self, key: str) -> bool:
        return self.features.get(key, False)

    def _restart(self) -> bool:
        self.restarted += 1
        return True

    def refused_update(self, *, pressed: bool = True) -> None:
        """An update that the busy plugin holds, by a press or by the timer: this rack has no checkout to pull."""
        assert self.updater._begin(update.CHECKING)
        said = f"{update.RESTART_WAITS} {'; '.join(self.plugin)}"
        self.updater._run_steps(lambda: (said, False), what=update.UPDATE_RUN, settles=True, pressed=pressed)

    # ── What it asks ──

    def _snapshot(self, rows) -> list[dict]:
        self.snapshots += 1
        return rows()

    def _worked(self, watch: bool) -> list[dict]:
        self.watches += watch
        return [dict(one) for one in self.worked]

    def _capability(self, setup: ReviewSetup) -> dict:
        self.readings += 1
        self.stops.append(dict(setup.stops))
        reason = self.reason if setup.on() else "off"
        return {"state": "unavailable", "reason": reason} if reason else {"state": "available"}

    def _review(self, packet: dict, model: str, _setup: ReviewSetup, *, on_sending: Callable[[], None], **_more) -> ReviewRun:
        assert model == DEFAULT_REVIEW_MODEL
        self.before_send()
        on_sending()
        self.packets.append(packet)
        return self.ends(packet)

    def answers(self, packet: dict, *defects: str) -> ReviewRun:
        """Every claim held, but for these defects of the first."""
        read, first = [packet["evidence"][-1]["id"]], packet["tasks"][0]["id"]
        coverage = [
            {
                "task": task["id"],
                "verdict": "refuted" if defects and task["id"] == first else "held",
                "checked": "Looked for it",
                "evidence": read,
            }
            for task in packet["tasks"]
        ]
        concerns = [
            {
                "kind": "defect",
                "task": first,
                "location": "src/rename.ts",
                "description": words,
                "impact": "A bare name",
                "example": "Rename twice",
                "evidence": read,
                "next_check": "Read the label",
            }
            for words in defects
        ]
        report = validate_report(packet, {"coverage": coverage, "concerns": concerns})
        return ReviewRun("complete", None, True, USAGE, report, review_counts(report))

    # ── What happens on the rack ──

    def passes(self, seconds: float = 0.0) -> None:
        """Time goes by, and then one look, with the attempt it started followed to its end."""
        self.now += seconds
        self.mono += seconds
        self.auto.tick()
        assert self.service.wait(10)

    def has(self, number: int, head: str | None = None, *, ago: float = 5.0, **more) -> str:
        """GitHub has a pull request, opened `ago` seconds before now. Its head."""
        head = head or self.commits(f"fix/{number}")
        self.github.has(
            number, head, **{"state": "OPEN", "createdAt": iso(self.now - ago), "headRefName": f"fix/{number}", **more}
        )
        return head

    def commits(self, name: str, files: dict[str, str] | None = None) -> str:
        """A branch of its own, for each change a text of its own."""
        return branch(self.rack, name, files or {f"src/{name.replace('/', '-')}.ts": f"{name}\n"})

    def switch(self, on: bool) -> None:
        self.features[REVIEW_AUTO_FEATURE] = on
        self.auto.switched()

    def restarts(self) -> None:
        """The next bridge, as it really starts: no transcript is followed until a hook names one."""
        self.rack.tracker = TranscriptTracker()
        self.sources = replace(self.sources, transcripts=self.rack.tracker)
        self.open()

    def worker(self, name: str = "rs-dev-a", lineage: str = A) -> Agent:
        agent = self.rack.agent(name, lineage)
        agent.ask("Renaming a session must keep its label.")
        return agent

    def opens(self, number: int = 12, agent: Agent | None = None, **more) -> str:
        """A session runs `gh pr create` and the bridge hears of it."""
        agent = agent or self.worker()
        head = self.has(number, **more)
        self.auto.note_tool(agent.name, CREATE)
        created(agent, number)
        return head

    def holds(self, reason: str) -> None:
        """The capability says no from now on, and the last yes is too old to stand."""
        self.reason = reason
        self.mono += auto_module.ROOM_SECONDS

    # ── What came of it ──

    def rows(self) -> dict[int, tuple[str, str | None]]:
        return {row["number"]: (row["state"], row["reason"]) for row in self.auto.view()["recent"]}

    def sent(self) -> int:
        return len(self.packets)

    def reviews(self) -> list[dict]:
        return [row["review"] for row in self.auto.view()["recent"] if row["review"] is not None]


@pytest.fixture
def rig(rack: Rack, github: GitHub, monkeypatch: pytest.MonkeyPatch) -> Iterator[Rig]:
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    made = Rig(rack, github, monkeypatch)
    made.passes(60)
    yield made
    monkeypatch.undo()
    time.tzset()


def tree(rig: Rig, agent: Agent, name: str) -> dict:
    """The worktree of `name` that this session works in, and the plugin's word of a pull request from it."""
    path = rig.rack.repo.parent / name.replace("/", "-")
    git(rig.rack.repo, "worktree", "add", "-q", str(path), name)
    agent.row["work_tree"] = {"path": str(path), "main": str(rig.rack.repo), "branch": name}
    return {"branch": name, "main": str(rig.rack.repo), "path": str(path), "session": None, "group": None}


def by_plugin(rig: Rig, number: int, by: str, place: dict, **more) -> dict:
    url = f"https://github.com/{SLUG}/pull/{number}"
    said = {"url": url, "state": "open", "draft": False, "opened_at": rig.now - 5, "by": by, **place, **more}
    rig.worked.append(said)
    return said


# ── How it is found, and whose it is ──────────────────────────────────────────────────────────────────────────────


def test_a_pull_request_a_session_opened_gets_one_review(rig: Rig) -> None:
    head = rig.opens()
    rig.passes(3)
    (review,) = rig.reviews()
    assert rig.rows() == {12: ("sent", None)} and review["state"] == "complete"
    assert review["target"] | {"lineage": A, "scope": "pull_request", "turn": "pr-12", "revision": head} == review["target"]
    assert review["label"] == "rs-dev-a" and rig.sent() == 1
    link_kept = rig.service.store.pull_of(review["id"])
    assert link_kept == f"https://github.com/{SLUG}/pull/12"
    for _ in range(5):
        rig.passes(300)
    assert rig.sent() == 1, "one, whatever goes by"


def test_a_call_that_takes_long_is_followed(rig: Rig) -> None:
    agent = rig.worker()
    rig.auto.note_tool(agent.name, CREATE)
    for _ in range(6):
        rig.passes(20)
    assert rig.rows() == {}
    rig.has(12)
    created(agent, 12)
    rig.passes(40)
    assert rig.sent() == 1


def test_a_conversation_with_nothing_new_is_not_read_again(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = rig.worker()
    reads: list[str] = []
    opened = PullReviews.opened
    monkeypatch.setattr(PullReviews, "opened", lambda self, lineage: reads.append(lineage) or opened(self, lineage))
    rig.auto.note_tool(agent.name, CREATE)
    for _ in range(10):
        rig.passes(60)
    assert reads == [A] and rig.auto._arms
    rig.passes(600)
    assert not rig.auto._arms, "and it is not followed for ever"


def test_a_codex_session_has_no_link_and_is_read_by_its_rollout(rig: Rig) -> None:
    codex = Codex(rig.rack)
    rig.sources = replace(
        rig.sources,
        kind_of=lambda profile: "codex" if profile == "cx" else "claude",
        rollout_of=lambda _p, _c: str(codex.rollout),
    )
    rig.open()
    codex.ask("Renaming a session must keep its label.")
    rig.has(12)
    rig.auto.note_tool(codex.name, CREATE)
    codex.ran("gh pr create --fill", f"https://github.com/{SLUG}/pull/12\n")
    rig.passes(3)
    assert rig.rows() == {12: ("sent", None)}


def test_a_call_whose_result_is_written_nowhere_counts_by_the_moment_it_was_opened(rig: Rig) -> None:
    """An MCP tool's, and a subagent's: the conversation has a link and no command with an answer."""
    agent = rig.worker()
    rig.has(11, ago=30 * 60)
    rig.store.switched(False)
    rig.now -= 3600
    rig.store.switched(True)  # so that 11 is not from before
    rig.now += 3600
    rig.has(12, ago=0)
    rig.auto.note_tool(agent.name, MCP)
    link(agent, 11)
    link(agent, 12)
    rig.passes(3)
    assert rig.rows() == {12: ("sent", None)}, "the other one was only read"


def test_two_codex_calls_close_together_get_a_review_each(rig: Rig) -> None:
    """The second begins before the first one's address was read, and its own comes later."""
    codex = Codex(rig.rack)
    rig.sources = replace(rig.sources, kind_of=lambda _profile: "codex", rollout_of=lambda _p, _c: str(codex.rollout))
    rig.open()
    codex.ask("Renaming a session must keep its label.")
    rig.auto.note_tool(codex.name, CREATE)
    rig.passes()
    rig.has(12)
    codex.ran("gh pr create --fill", f"https://github.com/{SLUG}/pull/12\n")
    rig.auto.note_tool(codex.name, CREATE)
    rig.passes(3)
    rig.has(13, ago=0)
    codex.ran("gh pr create --fill", f"https://github.com/{SLUG}/pull/13\n")
    for _ in range(4):
        rig.passes(15)
    assert rig.rows() == {12: ("sent", None), 13: ("sent", None)} and not rig.auto._arms


def test_two_calls_that_leave_only_links_get_a_review_each(rig: Rig) -> None:
    agent = rig.worker()
    rig.auto.note_tool(agent.name, MCP)
    rig.passes()
    rig.has(12, ago=0)
    link(agent, 12)
    rig.now += 130  # so that the second's is no longer near the first
    rig.auto.note_tool(agent.name, MCP)
    rig.passes(3)
    rig.has(13, ago=0)
    link(agent, 13)
    for _ in range(4):
        rig.passes(15)
    assert rig.rows() == {12: ("sent", None), 13: ("sent", None)} and not rig.auto._arms


def codex_rig(rig: Rig) -> Codex:
    """A Codex session: its rollout has no links, so what a call missed nobody brings back."""
    codex = Codex(rig.rack)
    rig.sources = replace(rig.sources, kind_of=lambda _profile: "codex", rollout_of=lambda _p, _c: str(codex.rollout))
    rig.open()
    codex.ask("Renaming a session must keep its label.")
    return codex


def test_one_from_before_the_call_does_not_end_the_wait_for_the_calls_own(rig: Rig) -> None:
    codex = codex_rig(rig)
    rig.has(12, ago=300)  # while no bridge listened, so no hook came
    rig.now += 600
    rig.store.switched(False)
    rig.store.switched(True, rig.now - 1200)
    codex.ran("gh pr create --fill", f"https://github.com/{SLUG}/pull/12\n")
    rig.auto.note_tool(codex.name, CREATE)
    rig.passes(3)
    assert rig.rows() == {12: ("sent", None)}
    rig.has(13, ago=0)
    codex.ran("gh pr create --fill", f"https://github.com/{SLUG}/pull/13\n")
    for _ in range(4):
        rig.passes(15)
    assert rig.rows() == {12: ("sent", None), 13: ("sent", None)} and not rig.auto._arms


def test_one_that_github_did_not_say_is_asked_about_again_beside_one_it_did(rig: Rig) -> None:
    codex = codex_rig(rig)
    rig.auto.note_tool(codex.name, CREATE)
    rig.has(13)
    links = "".join(f"https://github.com/{SLUG}/pull/{number}\n" for number in (12, 13))
    codex.ran("gh pr create --fill -H a; gh pr create --fill -H b", links)
    rig.passes(3)
    assert rig.rows() == {13: ("sent", None)}
    rig.has(12)
    for _ in range(4):
        rig.passes(15)
    assert rig.rows() == {12: ("sent", None), 13: ("sent", None)} and not rig.auto._arms


def test_a_call_in_the_next_conversation_does_not_end_the_wait_for_the_last(rig: Rig) -> None:
    """The name is used again at once: each conversation is followed in its own file."""
    first = rig.worker()
    rig.auto.note_tool(first.name, CREATE)
    rig.passes()
    second = rig.worker("rs-dev-a", B)
    rig.auto.note_tool(second.name, CREATE)
    rig.passes(3)
    for number, agent in ((12, first), (13, second)):
        rig.has(number)
        agent.call("Bash", {"command": "gh pr create --fill"}, f"https://github.com/{SLUG}/pull/{number}")
    rig.rack.tracker.update(second.name, str(second.transcript))
    for _ in range(4):
        rig.passes(15)
    assert rig.rows() == {12: ("sent", None), 13: ("sent", None)}


def test_one_that_was_only_mentioned_is_nobodys_work(rig: Rig) -> None:
    agent = rig.worker()
    rig.has(12)
    link(agent, 12)
    agent.say(f"See https://github.com/{SLUG}/pull/12")
    rig.auto.session_moved()
    for _ in range(4):
        rig.passes(30)
    assert rig.rows() == {} and rig.github.asked == []


def test_a_workers_pull_request_is_known_by_the_record_of_its_group(rig: Rig) -> None:
    """`lead ready`: the bridge opened it, and the worker's conversation has no word of it."""
    worker = rig.worker()
    head = rig.has(12)
    place = {"branch": "fix/12", "main": str(rig.rack.repo), "path": None, "session": "gone-by-now", "group": "g1"}
    rig.lead.workers["g1", "fix/12"] = A
    by_plugin(rig, 12, "group", place, draft=None, opened_at=None)
    rig.auto.heard("lead")
    rig.passes(3)
    assert rig.reviews()[0]["target"]["revision"] == head and rig.rows() == {12: ("sent", None)}
    assert [pull["number"] for pull in rig.auto.pulls.offer(worker.lineage, lambda _target: None)["pulls"]] == [12], "REVIEW too"


@pytest.mark.parametrize("way", ["conversation", "plugin", "both"])
def test_a_renamed_repositorys_pull_request_gets_its_one_review(rig: Rig, way: str) -> None:
    """The checkout's origin has the old name, and every address the new one."""
    agent = rig.worker()
    rig.github.renamed[SLUG] = NEW
    rig.has(12)
    if way != "conversation":
        by_plugin(rig, 12, "index", tree(rig, agent, "fix/12"), url=f"https://github.com/{NEW}/pull/12")
        rig.auto.heard("worktree")
    if way != "plugin":
        rig.auto.note_tool(agent.name, CREATE)
        created(agent, 12, NEW)
    for _ in range(3):
        rig.passes(31)
    (row,) = rig.auto.view()["recent"]
    assert (row["repo"], row["state"]) == (NEW, "sent") and rig.sent() == 1


@pytest.mark.parametrize("answers", [True, False])
def test_a_repository_renamed_meanwhile_gets_no_second_review(rig: Rig, answers: bool) -> None:
    """The same pull request, with a new commit, under the name the plugin reads now."""
    agent = rig.worker()
    rig.opens(12, agent)
    rig.passes(3)
    opened = rig.github.pulls[12]["createdAt"]
    rig.has(12, rig.commits("fix/12-more"), createdAt=opened)
    asked = len(rig.github.asked)
    by_plugin(rig, 12, "index", tree(rig, agent, "fix/12"), url=f"https://github.com/{NEW}/pull/12")
    rig.github.renamed[SLUG], rig.github.knows = NEW, answers
    rig.auto.heard("worktree")
    for _ in range(4):
        rig.passes(31)
    assert [(row["repo"], row["state"]) for row in rig.auto.view()["recent"]] == [(SLUG.lower(), "sent")] and rig.sent() == 1
    assert len(rig.github.asked) > asked


def test_the_same_number_in_another_repository_is_another_pull_request(rig: Rig) -> None:
    agent = rig.worker()
    rig.opens(12, agent)
    rig.passes(3)
    rig.github.renamed["tide-tools/elsewhere"] = NEW  # GitHub knows that name, and not as this one's
    by_plugin(rig, 12, "index", tree(rig, agent, "fix/12"), url=f"https://github.com/{NEW}/pull/12")
    rig.auto.heard("worktree")
    rig.passes(31)
    assert {row["repo"] for row in rig.auto.view()["recent"]} == {SLUG.lower(), NEW.lower()}


def test_a_name_that_github_does_not_say_is_waited_for(rig: Rig) -> None:
    agent = rig.worker()
    rig.github.renamed[SLUG], rig.github.knows = NEW, False
    rig.has(12)
    rig.auto.note_tool(agent.name, CREATE)
    created(agent, 12, NEW)
    rig.passes(3)
    assert rig.rows() == {} and rig.auto._arms
    rig.github.knows = True
    rig.auto.pulls.clock = lambda: rig.mono
    rig.auto.pulls._names.clear()
    rig.passes(60)
    assert rig.rows() == {12: ("sent", None)}


def test_one_of_another_repository_is_skipped_at_once(rig: Rig) -> None:
    """Its commits are not in the checkout of the session, and no wait brings them."""
    agent = rig.worker()
    rig.github.renamed["tide-tools/old"] = "tide-tools/another"
    rig.has(12)
    by_plugin(rig, 12, "index", tree(rig, agent, "fix/12"), url="https://github.com/tide-tools/another/pull/12")
    rig.auto.heard("worktree")
    rig.passes(3)
    assert rig.rows() == {12: ("skipped", "no_evidence")}


def test_a_group_of_no_run_is_known_by_its_session(rig: Rig) -> None:
    rig.worker("rs-dev-b", B)
    rig.has(12)
    place = {"branch": "fix/12", "main": str(rig.rack.repo), "path": None, "session": "rs-dev-b", "group": "g1"}
    by_plugin(rig, 12, "group", place, draft=None, opened_at=None)
    rig.auto.heard("worktree")
    rig.passes(3)
    assert rig.reviews()[0]["target"]["lineage"] == B


@pytest.mark.parametrize("by", ["button", "index"])
def test_one_from_a_worktree_is_of_the_session_that_works_there(rig: Rig, by: str) -> None:
    """The PR button, and what GitHub's list has: a subagent's, or one typed in another terminal."""
    rig.worker("rs-dev-b", B)
    agent = rig.worker()
    rig.has(12)
    by_plugin(rig, 12, by, tree(rig, agent, "fix/12"))
    rig.auto.heard("worktree")
    rig.passes(3)
    assert rig.reviews()[0]["target"]["lineage"] == A


def test_one_of_nobodys_waits_for_somebody_and_stores_nothing(rig: Rig) -> None:
    agent = rig.worker()
    rig.has(12)
    place = tree(rig, agent, "fix/12")
    there = agent.row.pop("work_tree")
    by_plugin(rig, 12, "index", place)
    rig.auto.session_moved()
    rig.passes(3)
    assert rig.rows() == {} and rig.github.asked == []
    agent.row["work_tree"] = there
    rig.auto.session_moved()
    rig.passes(31)
    assert rig.rows() == {12: ("sent", None)}


def test_a_plugin_that_fails_costs_only_what_it_knows(rig: Rig) -> None:
    rig.auto.worked = lambda _watch: 1 / 0
    rig.opens()
    rig.passes(3)
    assert rig.sent() == 1 and any("ZeroDivisionError" in line for line in rig.log)


def test_a_ship_branch_is_never_reviewed(rig: Rig) -> None:
    rig.opens(headRefName="ship/20261221-1000")
    rig.passes(3)
    rig.passes(60)
    assert rig.rows() == {} and rig.sent() == 0


def test_a_session_that_closed_at_once_is_still_reviewed(rig: Rig) -> None:
    """LEAD closes a worker as it lands: its seat has the transcript, and the main checkout the commits."""
    agent = rig.worker()
    rig.has(12)
    place = tree(rig, agent, "fix/12")
    rig.holds("not_proven")
    rig.auto.note_tool(agent.name, CREATE)
    created(agent, 12)
    rig.passes(3)
    assert rig.rows() == {12: ("waiting", None)}
    del rig.rack.agents[agent.name]
    git(rig.rack.repo, "worktree", "remove", "--force", place["path"])
    rig.reason = None
    rig.passes(300)
    assert rig.rows() == {12: ("sent", None)}


@pytest.mark.parametrize("held", ["a draft", "a full plan"])
@pytest.mark.parametrize("closed", [True, False])
def test_a_restart_loses_no_pull_request_that_waits(rig: Rig, held: str, closed: bool) -> None:
    """Its row has the seat. A session that is still there says nothing of its transcript until its next hook."""
    agent = rig.worker()
    if held == "a full plan":
        rig.holds("plan_window")
    head = rig.opens(12, agent, isDraft=held == "a draft")
    rig.passes(3)
    if closed:
        del rig.rack.agents[agent.name]
    rig.restarts()
    for _ in range(6):
        rig.passes(600)
    assert rig.rows() == {12: ("waiting", None)}
    rig.reason = None
    rig.has(12, head, createdAt=rig.github.pulls[12]["createdAt"])
    rig.passes(1800)
    assert rig.rows() == {12: ("sent", None)} and rig.reviews()[0]["label"] == "rs-dev-a"
    assert seat_in(rig) is None, "it names places on this machine, and is done with"


def test_a_codex_session_that_closed_is_found_again_after_a_restart(rig: Rig) -> None:
    codex = Codex(rig.rack)
    rig.sources = replace(rig.sources, kind_of=lambda _profile: "codex", rollout_of=lambda _p, _c: str(codex.rollout))
    rig.open()
    codex.ask("Renaming a session must keep its label.")
    rig.holds("plan_window")
    rig.has(12)
    rig.auto.note_tool(codex.name, CREATE)
    codex.ran("gh pr create --fill", f"https://github.com/{SLUG}/pull/12\n")
    rig.passes(3)
    rig.rack.agents.clear()
    rig.restarts()
    rig.reason = None
    rig.passes(300)
    assert rig.rows() == {12: ("sent", None)}


def seat_in(rig: Rig) -> dict | None:
    with rig.store.db.read() as conn:
        text = conn.execute("SELECT seat FROM auto_reviews").fetchone()["seat"]
    return json.loads(text) if text is not None else None


def test_a_stored_seat_has_places_and_no_word_of_the_conversation(rig: Rig) -> None:
    agent = rig.worker()
    rig.has(12, isDraft=True)
    by_plugin(rig, 12, "index", tree(rig, agent, "fix/12"), draft=True)
    rig.auto.heard("worktree")
    rig.passes(3)
    kept = seat_in(rig)
    assert kept == {
        "session": "rs-dev-a",
        "conversation": agent.conversation,
        "path": str(agent.transcript),
        "profile": None,
        "cwd": str(rig.rack.repo),
        "work_tree": agent.row["work_tree"],
    }
    rig.restarts()
    rig.auto.rename("rs-dev-a", "renamed", A)
    assert seat_in(rig) == {**kept, "session": "renamed"}


def test_a_stored_path_outside_the_transcripts_is_not_read(rig: Rig, tmp_path) -> None:
    agent = rig.worker()
    rig.opens(12, agent, isDraft=True)
    rig.passes(3)
    (waiting,) = rig.store.waiting()
    outside = tmp_path / "elsewhere.jsonl"
    outside.write_bytes(agent.transcript.read_bytes())
    for path, found in ((str(agent.transcript), True), (str(outside), False)):
        stored = json.dumps({**json.loads(waiting.seat), "path": path})
        assert (auto_module.seat_from(rig.sources, A, stored, 0.0) is not None) is found


def test_a_draft_is_never_given_up_for_its_seat(rig: Rig) -> None:
    """Nobody can say where its conversation is, and then its session is gone: that counts once it is ready."""
    agent = rig.worker()
    head = rig.has(12, isDraft=True)
    rig.sources = replace(rig.sources, conversation_of=lambda _name: None)
    rig.open()
    by_plugin(rig, 12, "index", tree(rig, agent, "fix/12"), draft=True)
    rig.auto.heard("worktree")
    rig.passes(3)
    for _ in range(4):
        rig.passes(1800)
    rig.rack.agents.clear()
    for _ in range(4):
        rig.passes(1800)
    assert rig.rows() == {12: ("waiting", None)}
    rig.has(12, head, createdAt=rig.github.pulls[12]["createdAt"])
    rig.passes(1800)
    rig.passes(40)
    assert rig.rows() == {12: ("skipped", "session_gone")}


def test_a_kill_right_after_the_create_loses_nothing(rig: Rig) -> None:
    """The bridge that saw the call is gone. The next one has the link in the transcript."""
    rig.opens()
    rig.open()
    rig.passes(3)
    assert rig.rows() == {12: ("sent", None)}


def test_a_session_renamed_meanwhile_keeps_its_pull_request(rig: Rig) -> None:
    agent = rig.worker()
    rig.auto.note_tool(agent.name, CREATE)
    rig.passes(3)
    rig.rack.agents["renamed"] = rig.rack.agents.pop(agent.name)
    agent.row["session"], agent.name = "renamed", "renamed"
    rig.auto.rename("rs-dev-a", "renamed", A)
    rig.has(12)
    created(agent, 12)
    rig.passes(10)
    assert rig.reviews()[0]["label"] == "renamed"


def test_a_rename_leaves_a_closed_session_of_the_same_name_alone(rig: Rig) -> None:
    """The name was given again: what waits is of the session that had it before."""
    rig.holds("plan_window")
    agent = rig.worker()
    rig.opens(12, agent)
    rig.auto.note_tool(agent.name, CREATE)  # a second call, so that its conversation is still followed
    rig.passes(3)
    del rig.rack.agents[agent.name]
    rig.auto.forget(agent.name)
    rig.worker("rs-dev-a", B)
    for lineage in (B, None):  # None: tmux did not say whose name it is
        rig.auto.rename("rs-dev-a", "another-work", lineage)
    kept = seat_in(rig)
    assert kept is not None and kept["session"] == "rs-dev-a"
    assert [arm.seat.name for arm in rig.auto._arms if arm.seat is not None] == ["rs-dev-a"]
    rig.reason = None
    rig.passes(400)
    assert [review["label"] for review in rig.reviews()] == ["rs-dev-a"]


# ── No backlog ────────────────────────────────────────────────────────────────────────────────────────────────────


def test_what_was_open_before_they_were_switched_on_gets_none(rig: Rig) -> None:
    rig.features[REVIEW_AUTO_FEATURE] = False
    rig.auto.switched()
    agent = rig.worker()
    head = rig.commits("fix/many")
    for number in range(1, 51):
        rig.has(number, head)
        created(agent, number)
        by_plugin(rig, number, "index", {"branch": f"b{number}", "main": str(rig.rack.repo), "path": str(rig.rack.repo)})
    rig.passes(60)
    rig.features[REVIEW_AUTO_FEATURE] = True
    rig.auto.switched()
    rig.auto.session_moved()
    for _ in range(5):
        rig.passes(20)
    assert rig.rows() == {} and rig.sent() == 0 and len(rig.github.asked) <= 1


def test_what_was_opened_during_a_pause_gets_none(rig: Rig) -> None:
    agent = rig.worker()
    rig.features[REVIEW_AUTO_FEATURE] = False
    rig.auto.switched()
    rig.opens(12, agent)
    rig.passes(30)
    assert rig.auto.view()["since"] is None
    rig.features[REVIEW_AUTO_FEATURE] = True
    rig.auto.switched()
    rig.auto.session_moved()
    rig.passes(30)
    assert rig.rows() == {} and rig.sent() == 0
    rig.opens(13, agent)
    rig.passes(3)
    assert rig.rows() == {13: ("sent", None)}


def test_what_waits_is_let_go_when_they_are_switched_off(rig: Rig) -> None:
    rig.holds("plan_window")
    rig.opens()
    rig.passes(3)
    assert rig.rows() == {12: ("waiting", None)}
    rig.features[REVIEW_AUTO_FEATURE] = False
    rig.auto.switched()
    assert rig.rows() == {12: ("skipped", "too_old")}


def test_a_restart_does_not_move_since(rig: Rig) -> None:
    since = rig.auto.view()["since"]
    rig.now += 500
    rig.open()
    assert since is not None and rig.auto.view()["since"] == since


def test_one_that_waited_too_long_is_skipped_for_good(rig: Rig) -> None:
    rig.holds("plan_window")
    rig.opens()
    rig.passes(3)
    rig.passes(2 * 3600 + 60)
    rig.reason = None
    rig.passes(300)
    assert rig.rows() == {12: ("skipped", "too_old")} and rig.sent() == 0


def test_one_found_long_after_it_was_opened_leaves_no_row(rig: Rig) -> None:
    rig.passes(3 * 3600)
    rig.opens(ago=2 * 3600 + 60)
    rig.passes(3)
    assert rig.rows() == {}


# ── What gets one ─────────────────────────────────────────────────────────────────────────────────────────────────


def test_a_draft_waits_until_it_is_ready(rig: Rig) -> None:
    head = rig.opens(isDraft=True)
    rig.passes(3)
    for _ in range(12):
        rig.passes(1800)
    assert rig.rows() == {12: ("waiting", None)}, "however long that takes"
    opened = rig.github.pulls[12]["createdAt"]
    rig.has(12, head, createdAt=opened)
    asked = len(rig.github.asked)
    rig.passes(1800)
    assert rig.rows() == {12: ("sent", None)} and len(rig.github.asked) > asked


def test_a_draft_the_plugin_says_is_ready_is_looked_at_now(rig: Rig) -> None:
    agent = rig.worker()
    head = rig.has(12, isDraft=True)
    said = by_plugin(rig, 12, "index", tree(rig, agent, "fix/12"), draft=True)
    rig.auto.heard("worktree")
    rig.passes(3)
    rig.has(12, head, createdAt=rig.github.pulls[12]["createdAt"])
    said["draft"] = False
    rig.passes(15)
    assert rig.rows() == {12: ("sent", None)}


def test_a_draft_the_plugins_old_list_has_as_ready_is_not_asked_about_at_every_look(rig: Rig) -> None:
    """`gh pr ready --undo`: GitHub's word is the newer one, and only a change of the list is news."""
    agent = rig.worker()
    head = rig.has(12, isDraft=True)
    said = by_plugin(rig, 12, "index", tree(rig, agent, "fix/12"))
    rig.auto.heard("worktree")
    rig.passes(3)
    asked = len(rig.github.asked)
    for _ in range(40):
        rig.passes(15)
    assert rig.rows() == {12: ("waiting", None)} and len(rig.github.asked) - asked <= 5
    said["draft"] = True
    rig.passes(15)
    rig.has(12, head, createdAt=rig.github.pulls[12]["createdAt"])
    said["draft"] = False
    rig.passes(15)
    assert rig.rows() == {12: ("sent", None)} and not rig.auto._drafts


@pytest.mark.parametrize(
    ("more", "said"),
    [
        ({"state": "MERGED"}, ("sent", None)),
        ({"state": "CLOSED"}, ("skipped", "closed")),
        ({"statusCheckRollup": [WAITING]}, ("sent", None)),
    ],
)
def test_a_merged_one_is_reviewed_and_a_closed_one_is_not(rig: Rig, more: dict, said: tuple) -> None:
    rig.opens(**more)
    rig.passes(3)
    assert rig.rows() == {12: said}


def test_documents_alone_get_none(rig: Rig) -> None:
    head = rig.commits("docs", {"docs/guide.md": "Words\n", "docs/rack.svg": "<svg/>\n"})
    rig.opens(12, rig.worker(), head=head, changedFiles=2)
    rig.passes(3)
    assert rig.rows() == {12: ("skipped", "docs_only")} and rig.sent() == 0
    rig.opens(13, rig.rack.agents["rs-dev-a"], head=head, changedFiles=3)
    rig.passes(3)
    assert rig.rows()[13] == ("sent", None), "GitHub counts a file that is not here"


@pytest.mark.parametrize(
    ("files", "prose"),
    [
        (["README.md", "docs/a.png", "LICENSE"], True),
        (["README.md", "src/a.ts"], False),
        (["requirements.txt"], False),
        (["requirements/dev.txt"], False),
        (["CMakeLists.txt"], False),
        (["notes.txt"], True),
        ([], False),
    ],
)
def test_what_is_prose(files: list[str], prose: bool) -> None:
    assert prose_only(files) is prose


def test_the_key_is_one_for_every_case_of_a_name() -> None:
    assert key_of("https://github.com/Tide-Tools/Board/pull/12") == (SLUG, 12)
    assert key_of("https://github.com/tide-tools/board/issues/12") is None and key_of(None) is None


def test_commits_that_are_not_here_are_waited_for_and_then_given_up(rig: Rig) -> None:
    rig.opens(headRefOid="ab" * 20)
    rig.passes(3)
    assert rig.rows() == {12: ("waiting", None)}
    asked = len(rig.github.asked)
    rig.passes(5)
    assert len(rig.github.asked) == asked, "not at each look"
    for _ in range(8):
        rig.passes(600)
    assert rig.rows() == {12: ("skipped", "no_evidence")}


def test_github_that_does_not_answer_is_asked_again(rig: Rig) -> None:
    rig.opens()
    kept = rig.github.pulls.pop(12)
    rig.passes(3)
    assert rig.rows() == {}
    rig.github.pulls[12] = kept
    rig.passes(40)
    assert rig.rows() == {12: ("sent", None)}


def test_a_session_nobody_can_find_is_gone(rig: Rig) -> None:
    rig.holds("plan_window")
    rig.opens()
    rig.passes(3)
    rig.rack.agents.pop("rs-dev-a").transcript.unlink()  # and with it what its seat names
    rig.restarts()
    rig.reason = None
    rig.passes(3)
    assert rig.rows() == {12: ("waiting", None)}
    rig.passes(40)
    assert rig.rows() == {12: ("skipped", "session_gone")}


def test_a_client_whose_conversation_is_not_read_is_unsupported(rig: Rig) -> None:
    agent = rig.worker()
    rig.sources = replace(rig.sources, kind_of=lambda _profile: "antigravity")
    rig.open()
    rig.has(12)
    by_plugin(rig, 12, "button", tree(rig, agent, "fix/12"))
    rig.auto.heard("worktree")
    rig.passes(3)
    assert rig.rows() == {12: ("skipped", "unsupported")}


# ── One review, and no second ─────────────────────────────────────────────────────────────────────────────────────


def test_a_push_buys_no_second_review(rig: Rig) -> None:
    agent = rig.worker()
    rig.opens(12, agent)
    rig.passes(3)
    rig.has(12, rig.commits("fix/more"))
    created(agent, 12)
    rig.auto.note_tool(agent.name, CREATE)
    rig.passes(60)
    assert rig.sent() == 1


def test_a_head_that_moved_before_it_was_sent_is_reviewed_as_it_is_now(rig: Rig) -> None:
    rig.opens()
    new = rig.commits("fix/new")

    def moves() -> None:
        rig.before_send = lambda: None
        rig.has(12, new)

    rig.before_send = moves
    rig.passes(3)
    assert rig.sent() == 0 and rig.reviews()[0]["reason"] == "evidence_changed"
    rig.passes(15)
    assert rig.sent() == 1 and rig.reviews()[0]["target"]["revision"] == new


def test_an_attempt_that_never_gets_sent_is_given_up(rig: Rig) -> None:
    rig.opens()
    rig.ends = lambda _packet: pytest.fail("sent")

    def fails() -> None:
        raise OSError

    rig.before_send = fails
    for _ in range(6):
        rig.passes(60)
    assert rig.rows() == {12: ("skipped", "gave_up")} and rig.auto.view()["today"]["reviews"] == 0


def test_a_plan_that_filled_up_meanwhile_costs_one_try_and_not_all(rig: Rig) -> None:
    """The launch reads the capability again. What it says then holds the next look too."""
    rig.opens()
    answers = rig.ends

    def full(_packet: dict, *_rest, **_more) -> ReviewRun:
        rig.reason = "plan_window"
        return ReviewRun("incomplete", "plan_window", False)

    rig.monkeypatch.setattr(review_service, "run_review", full)
    for _ in range(6):
        rig.passes(15)
    assert rig.rows() == {12: ("waiting", None)} and rig.store.waiting()[0].tries == 1
    assert rig.auto.view()["waits"] == "plan_window"
    rig.monkeypatch.setattr(review_service, "run_review", rig._review)
    rig.reason, rig.ends = None, answers
    rig.passes(300)
    assert rig.rows() == {12: ("sent", None)}


@pytest.mark.parametrize("reason", ["timeout", "client_error", "bad_output"])
def test_one_that_was_sent_is_never_sent_again(rig: Rig, reason: str) -> None:
    rig.ends = lambda _packet: unanswered(reason)
    rig.opens()
    for _ in range(5):
        rig.passes(60)
    rig.open()
    rig.passes(60)
    assert rig.sent() == 1 and rig.rows() == {12: ("sent", None)}


def test_a_restart_between_the_reservation_and_the_send_tries_again(rig: Rig) -> None:
    """Killed there, the row is bound and nothing was sent."""
    rig.opens()
    rig.holds("plan_window")
    rig.passes(3)
    (waiting,) = rig.store.waiting()
    target = {"lineage": A, "conversation": "c1", "turn": "pr-12", "scope": "pull_request", "revision": "ab" * 20}
    rig.service.store.claim(
        target, label="x", model="opus", bind=lambda conn, audit, new: rig.store.bind(conn, waiting, audit, new)
    )
    assert rig.rows() == {12: ("sent", None)} and rig.auto.view()["now"]["number"] == 12
    rig.reason = None
    rig.open()
    assert rig.auto.view()["now"] is None
    rig.passes(3)
    assert rig.sent() == 1 and rig.rows() == {12: ("sent", None)}


def test_a_restart_after_the_send_does_not(rig: Rig) -> None:
    rig.opens()
    rig.ends = lambda _packet: rig.service.store.recover() and unanswered("client_error")
    rig.passes(3)
    rig.open()
    rig.passes(60)
    assert rig.sent() == 1 and rig.reviews()[0]["reason"] == "interrupted"


def press(rig: Rig, number: int = 12) -> str:
    """REVIEW on the same pull request. The audit."""
    offer = rig.auto.pulls.offer(A, lambda _target: None)
    target = next(pull["target"] for pull in offer["pulls"] if pull["number"] == number)
    reply = rig.service.act({"action": "start", "target": target, "model": "opus"})
    assert rig.service.wait(10)
    return reply["review"]["id"]


def test_a_press_that_came_first_is_the_review(rig: Rig) -> None:
    rig.holds("plan_window")
    rig.opens()
    rig.passes(3)
    rig.reason = None
    press(rig)
    rig.passes(300)
    assert rig.sent() == 1 and rig.rows() == {12: ("skipped", "reviewed")}


def test_a_press_that_was_cancelled_is_a_no_and_no_review(rig: Rig) -> None:
    rig.holds("plan_window")
    rig.opens()
    rig.passes(3)
    rig.reason = None
    rig.before_send = lambda: rig.service.switched_off()  # as a cancel does, whatever its id is
    press(rig)
    rig.before_send = lambda: None
    rig.passes(300)
    assert rig.sent() == 0 and rig.rows() == {12: ("skipped", "cancelled")}


def test_a_cancel_and_then_a_rerun_is_a_review(rig: Rig) -> None:
    rig.holds("plan_window")
    rig.opens()
    rig.passes(3)
    rig.reason = None
    rig.before_send = lambda: rig.service.switched_off()
    cancelled = press(rig)
    rig.before_send = lambda: None
    rig.service.act({"action": "rerun", "id": cancelled, "model": "opus"})
    assert rig.service.wait(10)
    rig.passes(300)
    assert rig.sent() == 1 and rig.rows() == {12: ("skipped", "reviewed")}


def test_a_press_cancelled_just_before_the_start_is_a_no_too(rig: Rig) -> None:
    """Between the look and the start: the transaction that would bind it says which."""
    rig.holds("plan_window")
    rig.opens()
    rig.passes(3)
    rig.reason = None
    rig.before_send = lambda: rig.service.switched_off()
    press(rig)
    rig.before_send = lambda: None
    rig.monkeypatch.setattr(AutoReviewStore, "reviewed", lambda *_asked: None)
    rig.passes(300)
    assert rig.sent() == 0 and rig.rows() == {12: ("skipped", "cancelled")}


def test_a_press_after_it_gets_the_same_report(rig: Rig) -> None:
    rig.opens()
    rig.passes(3)
    assert press(rig) == rig.reviews()[0]["id"] and rig.sent() == 1


def test_a_cancel_is_final(rig: Rig) -> None:
    rig.opens()
    rig.before_send = lambda: rig.service.cancel(rig.reviews()[0]["id"])
    for _ in range(4):
        rig.passes(60)
    assert rig.sent() == 0 and len(rig.reviews()) == 1 and rig.reviews()[0]["reason"] == "cancelled"


def test_a_rerun_is_the_operators_and_no_automatic_one(rig: Rig) -> None:
    rig.ends = lambda _packet: unanswered("timeout")
    rig.opens()
    rig.passes(3)
    rig.ends = rig.answers
    rig.service.act({"action": "rerun", "id": rig.reviews()[0]["id"], "model": "opus"})
    assert rig.service.wait(10)
    assert rig.sent() == 2 and rig.auto.view()["today"]["reviews"] == 1 and len(rig.reviews()) == 1


def test_a_lead_step_that_gets_a_review_is_waited_for(rig: Rig) -> None:
    rig.lead.said[A] = Cover("waits", rig.now)
    rig.opens()
    rig.passes(3)
    assert rig.rows() == {12: ("waiting", None)}
    rig.lead.said[A] = Cover("reviewed")
    rig.passes(15)
    assert rig.rows() == {12: ("skipped", "reviewed")} and rig.sent() == 0


def test_a_lead_step_whose_review_never_comes_is_not_waited_for_for_ever(rig: Rig) -> None:
    """Its worker opened the pull request and worked on: the wait for the review begins at the delivery."""
    rig.lead.said[A] = Cover("working")
    rig.opens()
    rig.passes(3)
    rig.passes(40 * 60)
    assert rig.rows() == {12: ("waiting", None)} and rig.sent() == 0
    rig.lead.said[A] = Cover("waits", rig.now)
    rig.passes(29 * 60)
    assert rig.rows() == {12: ("waiting", None)}
    rig.passes(2 * 60)
    assert rig.rows() == {12: ("sent", None)}


# ── What holds them ───────────────────────────────────────────────────────────────────────────────────────────────


def test_one_at_a_time(rig: Rig) -> None:
    a, b = rig.worker(), rig.worker("rs-dev-b", B)
    rig.opens(12, a)
    rig.opens(13, b)
    seen: list[str | None] = []
    rig.before_send = lambda: seen.append(rig.auto.view()["waits"]) or rig.auto.tick()
    rig.passes(3)
    assert rig.sent() == 1 and seen == ["busy"]
    rig.passes(15)
    assert rig.sent() == 2


def test_the_plan_has_lower_stops_for_them_than_for_a_press(rig: Rig) -> None:
    rig.opens()
    rig.passes(3)
    assert rig.stops and all(stops == dict(auto_module.STOPS) for stops in rig.stops)
    rig.holds("plan_window")
    assert rig.service.unavailable(auto_module.STOPS) == "plan_window"
    assert rig.service.last_reason() is None, "a page is never told that a press has no room"
    rig.reason = None
    assert rig.service.capability()["state"] == "available" and rig.stops[-1] != dict(auto_module.STOPS)


def test_a_refusal_is_not_asked_about_at_every_look(rig: Rig) -> None:
    rig.holds("no_login")
    rig.opens()
    rig.passes(60)
    before = rig.readings
    for _ in range(10):
        rig.passes(15)
    assert rig.readings == before and rig.auto.view()["waits"] == "no_login"
    rig.reason = None
    rig.passes(300)
    assert rig.rows() == {12: ("sent", None)} and rig.auto.view()["waits"] is None


def test_the_limit_is_of_what_was_sent_today(rig: Rig) -> None:
    agent = rig.worker()
    rig.auto.set_limit(2)
    for number in (12, 13, 14):
        rig.opens(number, agent)
        rig.passes(15)
    rig.passes(15)
    assert rig.rows() == {12: ("sent", None), 13: ("sent", None), 14: ("skipped", "day_full")}
    assert rig.auto.view()["waits"] == "day_full"
    rig.passes(midnight(rig.now, -1) - rig.now + 1)
    assert rig.auto.view()["waits"] is None and rig.rows()[14] == ("skipped", "day_full"), "no queue for tomorrow"
    rig.opens(15, agent)
    rig.passes(3)
    assert rig.rows()[15] == ("sent", None) and rig.auto.view()["today"]["reviews"] == 1


def test_a_draft_is_not_over_the_limit_while_it_is_one(rig: Rig) -> None:
    agent = rig.worker()
    rig.auto.set_limit(1)
    rig.opens(12, agent)
    rig.passes(3)
    rig.opens(13, agent, isDraft=True)
    rig.passes(3)
    rig.passes(3000)
    assert rig.rows()[13] == ("waiting", None)


def test_two_stores_cannot_pass_the_limit_together(rig: Rig) -> None:
    """The last one of the day is asked for twice, and both are bound: one is sent."""
    a, b = rig.worker(), rig.worker("rs-dev-b", B)
    rig.auto.set_limit(1)
    rig.opens(12, a)
    rig.opens(13, b)
    rig.holds("plan_window")
    rig.passes(3)
    first, second = rig.store.waiting()
    other = AutoReviewStore(rig.store.db, clock=rig.store.clock)
    reviews = rig.service.store

    def bound(store: AutoReviewStore, pull, number: int) -> str:
        target = {"lineage": A, "conversation": "c1", "turn": f"pr-{number}", "scope": "pull_request", "revision": "ab" * 20}
        write = reviews.claim(target, label="x", model="opus", bind=lambda conn, audit, new: store.bind(conn, pull, audit, new))
        reviews.pin(write.review.id, "sha256:" + "e" * 64)
        return write.review.id

    one = bound(rig.store, first, 12)
    with pytest.raises(auto_module._NotNow):
        bound(other, second, 13)
    assert reviews.send(one, allowed=lambda conn, audit: rig.store.may_send(conn, first, audit)).changed
    reviews.finish(one, NoReportEnd("timeout"))
    with pytest.raises(auto_module._NotNow):
        bound(other, second, 13)
    with rig.store.db.read() as conn:
        assert not other.may_send(conn, second, one) and other.sent_today(conn) == 1


def test_a_limit_lowered_while_one_starts_holds_it(rig: Rig) -> None:
    agent = rig.worker()
    rig.opens(12, agent)
    rig.passes(3)
    rig.opens(13, agent)
    rig.before_send = lambda: rig.store.set_limit(1)
    rig.passes(3)
    assert rig.sent() == 1
    rig.passes(15)
    assert rig.rows()[13] == ("skipped", "day_full")


def test_off_before_the_send_stops_it_and_after_the_send_lets_it_finish(rig: Rig) -> None:
    agent = rig.worker()

    def off() -> None:
        rig.features[REVIEW_AUTO_FEATURE] = False
        rig.auto.switched()

    rig.opens(12, agent)
    rig.before_send = off
    rig.passes(3)
    assert rig.sent() == 0 and rig.reviews()[0]["reason"] == "interrupted"
    rig.passes(3)
    assert rig.rows()[12] == ("skipped", "too_old"), "nothing was sent, and the page does not say so until they run again"
    rig.before_send = lambda: None
    rig.features[REVIEW_AUTO_FEATURE] = True
    rig.auto.switched()
    rig.passes(15)
    assert rig.rows()[12] == ("skipped", "too_old")
    rig.opens(13, agent)
    rig.ends = lambda packet: off() or rig.answers(packet)
    rig.passes(3)
    assert rig.sent() == 1 and rig.reviews()[0]["state"] == "complete"


def test_off_and_on_while_one_starts_leaves_it_in_the_past(rig: Rig) -> None:
    rig.opens()
    rig.before_send = lambda: [rig.switch(on) for on in (False, True)]
    rig.passes(3)
    rig.passes(15)
    assert rig.sent() == 0 and rig.rows() == {12: ("skipped", "too_old")}


def test_a_need_switched_off_while_one_starts_lets_it_wait(rig: Rig) -> None:
    rig.opens()
    rig.before_send = lambda: rig.features.update(shared_memory=False)
    rig.passes(3)
    rig.passes(3)
    assert rig.sent() == 0 and rig.rows() == {12: ("waiting", None)}


def test_a_restart_while_they_are_paused_leaves_nothing_waiting(rig: Rig) -> None:
    rig.opens()
    rig.before_send = lambda: rig.switch(False)
    rig.passes(3)
    rig.open()
    assert rig.auto.view()["waiting"] == 0 and rig.rows() == {12: ("skipped", "too_old")}


def locked(store: AutoReviewStore, *_asked) -> bool:
    raise sqlite3.OperationalError("database is locked")


def test_a_switch_the_file_could_not_take_counts_from_the_press(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    rig.switch(False)
    agent = rig.worker()
    rig.passes(30)
    with monkeypatch.context() as busy:
        busy.setattr(AutoReviewStore, "switched", locked)
        rig.switch(True)
    pressed = rig.now
    assert rig.store.since() is None and any("OperationalError" in line for line in rig.log)
    rig.now += 10
    rig.opens(12, agent, ago=5)
    rig.passes(3)
    assert rig.store.since() == pressed and rig.rows() == {12: ("sent", None)}


def test_a_pause_the_file_could_not_take_is_still_one(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    rig.holds("plan_window")
    rig.opens()
    rig.passes(3)
    rig.reason = None
    with monkeypatch.context() as busy:
        busy.setattr(AutoReviewStore, "switched", locked)
        for on in (False, True):
            rig.now += 1
            rig.switch(on)
    rig.passes(300)
    assert rig.sent() == 0 and rig.rows() == {12: ("skipped", "too_old")} and not rig.auto._owed


def test_a_pause_the_file_could_not_take_stops_one_that_starts(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    def off_and_on() -> None:
        with monkeypatch.context() as busy:
            busy.setattr(AutoReviewStore, "switched", locked)
            for on in (False, True):
                rig.switch(on)

    rig.opens()
    rig.before_send = off_and_on
    rig.passes(3)
    rig.passes(3)
    assert rig.sent() == 0 and rig.rows() == {12: ("skipped", "too_old")}


def test_a_look_beside_a_send_owes_nothing(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every look asks which way the switch stands. While that is being read nothing is owed, so a send is not refused."""
    owed: list[int] = []
    switched = AutoReviewStore.switched
    monkeypatch.setattr(AutoReviewStore, "switched", lambda self, *way: owed.append(len(rig.auto._owed)) or switched(self, *way))
    rig.opens()
    rig.passes(3)
    assert rig.sent() == 1 and owed == []
    rig.switch(False)
    assert owed == [1] and rig.auto._owed == []


@pytest.mark.parametrize("need", REVIEW_AUTO_NEEDS)
def test_a_switch_they_need_holds_them(rig: Rig, need: str) -> None:
    rig.features[need] = False
    rig.auto.switched()
    rig.opens()
    rig.passes(3)
    view = rig.auto.view()
    assert rig.rows() == {} and view["on"] and view["needs"] == [need]
    rig.features[need] = True
    rig.auto.switched()
    rig.passes(3)
    assert rig.rows() == {12: ("sent", None)}, "they were on all the while"


def test_three_without_a_report_stop_them_until_they_are_switched_again(rig: Rig) -> None:
    agent = rig.worker()
    rig.ends = lambda _packet: unanswered("timeout")
    for number in (12, 13, 14, 15):
        rig.opens(number, agent)
        rig.passes(15)
    rig.passes(15)
    assert rig.sent() == 3 and rig.rows()[15] == ("waiting", None) and rig.auto.view()["waits"] == "failing"
    for on in (False, True):
        rig.now += 1
        rig.features[REVIEW_AUTO_FEATURE] = on
        rig.auto.switched()
    rig.ends = rig.answers
    rig.passes(5)
    assert rig.auto.view()["waits"] is None
    rig.opens(16, agent, ago=0)
    rig.passes(3)
    assert rig.rows()[16] == ("sent", None) and rig.sent() == 4


@pytest.mark.parametrize(("reason", "waits"), [("interrupted", None), ("client_error", "failing")])
def test_three_that_a_restart_cut_off_say_nothing_of_the_reviewer(rig: Rig, reason: str, waits: str | None) -> None:
    agent = rig.worker()

    def ends(_packet: dict) -> ReviewRun:
        if reason == "interrupted":
            rig.service.store.recover()
        return unanswered("client_error")

    rig.ends = ends
    for number in (12, 13, 14):
        rig.opens(number, agent)
        rig.passes(15)
    assert [review["reason"] for review in rig.reviews()] == [reason] * 3 and rig.auto.view()["waits"] == waits


# ── A restart that waits ──────────────────────────────────────────────────────────────────────────────────────────
# The updater is the real one, on this rig's clock. How long it asks for room has its own tests, in `test_update.py`.


def starts(rig: Rig, looks: int, every: float = 15.0) -> list[float]:
    """Seconds from now to each review that is sent in so many looks."""
    began, before, found = rig.mono, rig.sent(), list[float]()
    for _ in range(looks):
        rig.passes(every)
        found += [rig.mono - began] * (rig.sent() - before - len(found))
    return found


def test_a_sent_review_holds_a_restart_and_the_next_one_makes_room_for_it(rig: Rig) -> None:
    agent, seen = rig.worker(), []
    rig.opens(12, agent)
    rig.opens(13, agent)
    rig.before_send = lambda: seen.append(rig.service.busy_reasons())

    def pressed(packet: dict) -> ReviewRun:
        seen.append(rig.service.busy_reasons())
        rig.updater.restart()
        return rig.answers(packet)

    rig.ends = pressed
    rig.passes(3)
    assert seen == [[], ["reviewing pull request #13"]] and rig.service.busy_reasons() == [] and rig.restarted == 0
    rig.ends = rig.answers
    rig.passes(60)
    assert rig.sent() == 1 and rig.rows()[12] == ("waiting", None) and rig.auto.view()["waits"] == "restart"
    rig.passes(update.ROOM_SECONDS)
    assert rig.sent() == 2 and rig.auto.view()["waits"] is None


def test_the_view_says_restart_only_while_something_waits_for_it(rig: Rig) -> None:
    agent = rig.worker()
    rig.plugin = ["answer queued for s"]
    rig.updater.restart()
    rig.passes(3)
    assert rig.auto.view()["waits"] is None, "nothing waits"
    rig.opens(12, agent)
    rig.passes(3)
    view = rig.auto.view()
    assert (view["waits"], view["waiting"], view["now"]) == ("restart", 1, None)
    rig.auto._room = (rig.mono, "plan_window")
    assert rig.auto.view()["waits"] == "plan_window", "that one the operator can do something about"
    rig.auto._room = None
    rig.switch(False)
    assert rig.auto.view()["waits"] is None


@pytest.mark.parametrize("auto_update", [True, False])
def test_a_plugin_that_stays_busy_loses_no_pull_request(rig: Rig, auto_update: bool) -> None:
    """The timer is refused again every 30 s, and that is still the one hold."""
    agent = rig.worker()
    rig.features[AUTO_UPDATE] = auto_update
    rig.plugin = ["answer queued for s"]
    rig.refused_update(pressed=not auto_update)
    for number in range(12, 16):
        rig.opens(number, agent)
    sent = []
    for _ in range(480):  # two hours
        rig.passes(15)
        sent.append(rig.sent())
        if auto_update and len(sent) % 2:
            rig.refused_update(pressed=False)
    first = (sent.index(1) + 1) * 15
    assert update.HOLD_SECONDS <= first <= update.HOLD_SECONDS + 30 and sent[sent.index(1) + 8] == 4
    assert set(rig.rows().values()) == {("sent", None)}


@pytest.mark.parametrize("kind", ["a pressed restart", "an update"])
def test_an_old_refusal_slows_nothing(rig: Rig, kind: str) -> None:
    """No page reads `/update`, and nobody presses again. Each review is busy itself when it ends."""
    agent = rig.worker()
    rig.plugin = ["creating worktree feat-x"]
    rig.updater.restart() if kind == "a pressed restart" else rig.refused_update()
    rig.plugin = []
    rig.passes(3600)
    for number in range(12, 16):
        rig.opens(number, agent)
    assert starts(rig, 8) == [15, 30, 45, 60]
    assert rig.updater._waiting is None, "and the sentence is gone with no page open"


def test_a_press_is_given_room_again(rig: Rig) -> None:
    agent = rig.worker()
    rig.plugin = ["creating worktree feat-x"]
    rig.updater.restart()
    rig.opens(12, agent)
    assert starts(rig, 40) == []
    rig.updater.restart()
    rig.plugin = []
    assert starts(rig, 40) == [update.ROOM_SECONDS]


def test_nothing_is_sent_once_a_restart_was_let_through(rig: Rig) -> None:
    """Pressed while the sandbox is proved: nothing is busy yet, so the restart is made, and it would cut the review off."""
    rig.opens()
    rig.before_send = rig.updater.restart
    rig.passes(3)
    assert rig.restarted == 1 and rig.sent() == 0 and rig.updater.view()["phase"] == "restarting"
    rig.before_send = lambda: None
    rig.restarts()
    assert rig.rows() == {12: ("waiting", None)}
    rig.passes(40)
    assert rig.rows() == {12: ("sent", None)} and rig.sent() == 1


def test_a_press_is_not_sent_either_once_the_bridge_leaves(rig: Rig) -> None:
    agent = rig.worker()
    rig.switch(False)
    rig.opens(12, agent)
    rig.before_send = rig.updater.restart
    press(rig, 12)
    (review,) = rig.service.history()["reviews"]
    assert (review["reason"], review["sent_at"]) == ("interrupted", None) and rig.restarted == 1 and rig.sent() == 0


def test_a_restart_asked_for_as_one_is_sent_is_refused(rig: Rig) -> None:
    """The other order: it says that it is busy first, and the run reads that after it said that it is leaving."""
    rig.opens()
    rig.ends = lambda packet: rig.updater.restart() or rig.answers(packet)
    rig.passes(3)
    assert rig.restarted == 0 and rig.rows() == {12: ("sent", None)}


def test_a_report_between_two_failures_is_no_row_of_them(rig: Rig) -> None:
    agent, ends = rig.worker(), iter(["timeout", "timeout", None, "timeout"])

    def says(packet: dict) -> ReviewRun:
        reason = next(ends)
        return unanswered(reason) if reason else rig.answers(packet)

    rig.ends = says
    for number in (12, 13, 14, 15):
        rig.opens(number, agent)
        rig.passes(15)
    assert rig.sent() == 4 and rig.auto.view()["waits"] is None


@pytest.mark.parametrize("reason", ["not_subscription", "plan_window"])
def test_one_that_the_plan_did_not_pay_for_stops_them_at_once(rig: Rig, reason: str) -> None:
    rig.ends = lambda _packet: unanswered(reason, USAGE)
    agent = rig.worker()
    rig.opens(12, agent)
    rig.passes(3)
    assert rig.auto.view()["waits"] == "billed"
    rig.holds("plan_window")
    rig.auto._room = (rig.mono, "plan_window")
    assert rig.auto.view()["waits"] == "billed", "the plan's own reason would hide it"
    rig.reason = None
    rig.opens(13, agent)
    rig.passes(600)
    assert rig.sent() == 1 and rig.rows()[13] == ("waiting", None)
    for on in (False, True):
        rig.now += 1
        rig.switch(on)
    rig.passes(3)
    assert rig.auto.view()["waits"] is None


def test_a_press_always_finds_room_in_the_store(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auto_module, "REVIEW_STORE_MAX", 1)
    agent = rig.worker()
    rig.opens(12, agent)
    rig.passes(3)
    rig.opens(13, agent)
    rig.passes(15)
    assert rig.rows()[13] == ("waiting", None) and rig.auto.view()["waits"] == "store_full"
    press(rig, 13)
    assert rig.sent() == 2


# ── A look with nothing to do ─────────────────────────────────────────────────────────────────────────────────────


def test_an_idle_look_asks_nobody(rig: Rig) -> None:
    rig.opens()
    rig.passes(3)
    for _ in range(10):
        rig.passes(100)
    assert not rig.auto._open
    before = (len(rig.github.asked), rig.watches, rig.readings, rig.snapshots)
    for _ in range(20):
        rig.passes(15)
    assert (len(rig.github.asked), rig.watches, rig.readings, rig.snapshots) == before


def test_switched_off_a_look_does_nothing(rig: Rig) -> None:
    rig.features[REVIEW_AUTO_FEATURE] = False
    rig.auto.switched()
    before = (rig.watches, rig.readings, rig.snapshots)
    rig.auto.note_tool(rig.worker().name, CREATE)
    rig.auto.session_moved()
    rig.passes(3)
    assert (rig.watches, rig.readings, rig.snapshots) == before and not rig.auto._arms and not rig.auto._open


def test_the_list_is_looked_at_after_something_moved_and_then_no_more(rig: Rig) -> None:
    for _ in range(20):
        rig.passes(15)
    before = rig.watches
    rig.auto.session_moved()
    rig.passes()
    for _ in range(40):
        rig.passes(15)
    assert rig.watches == before + 3


def test_a_tool_that_opens_nothing_wakes_nobody(rig: Rig) -> None:
    rig.passes(600)
    for command in ("gh pr view 12", "git push", "echo gh pr list"):
        rig.auto.note_tool("rs-dev-a", {"tool_name": "Bash", "tool_input": {"command": command}})
    assert not rig.auto._arms and not rig.auto._open


# ── What it says ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_the_view_counts_by_the_day_it_was_sent(rig: Rig) -> None:
    agent = rig.worker()
    rig.ends = lambda packet: rig.answers(packet, "The label is lost", "And the other one")
    rig.opens(12, agent)
    rig.passes(3)
    rig.passes(86400)
    rig.ends = lambda _packet: unanswered("timeout")  # what it used is not known
    rig.opens(13, agent)
    rig.passes(3)
    rig.ends = rig.answers
    rig.opens(14, agent)
    rig.passes(3)
    view = rig.auto.view()
    assert set(view) == set(AutoView.__annotations__)
    yesterday, today = view["days"][-2:]
    assert today == view["today"] and len(view["days"]) == 7
    assert yesterday == {"day": "2026-12-21", "reviews": 1, "bugs": 2, "unknown": 0} | USAGE
    assert today == {"day": "2026-12-22", "reviews": 2, "bugs": 0, "unknown": 1} | USAGE
    assert view["days"][0] == {"day": "2026-12-16", "reviews": 0, "bugs": 0, "unknown": 0} | dict.fromkeys(USAGE, 0)


@pytest.mark.parametrize(("reason", "took"), [("timeout", 180_000), ("interrupted", 0)])
def test_a_day_nobody_has_a_price_for_has_none_and_still_has_its_time(rig: Rig, reason: str, took: int) -> None:
    """The end of an interrupted one is when the next bridge started, and says nothing of the time it took."""

    def ends(_packet: dict) -> ReviewRun:
        rig.now += 180
        if reason == "interrupted":
            rig.service.store.recover()
        return unanswered("timeout")

    rig.ends = ends
    rig.opens()
    rig.passes(3)
    today = rig.auto.view()["today"]
    assert rig.reviews()[0]["reason"] == reason and today["duration_ms"] == took
    assert today["list_usd"] is None and (today["reviews"], today["unknown"]) == (1, 1)


def test_the_one_that_runs_is_named(rig: Rig) -> None:
    seen: list[dict] = []
    rig.before_send = lambda: seen.append(rig.auto.view())
    rig.opens()
    rig.passes(3)
    (view,) = seen
    (row,) = view["recent"]
    assert view["now"] == {"repo": SLUG, "number": 12, "title": "Change 12", "started_at": rig.now, "review": row["review"]["id"]}
    assert row["state"] == "sent" and row["review"]["state"] == "reserved" and rig.auto.view()["now"] is None


def test_a_title_is_one_clean_line_and_never_in_the_log(rig: Rig) -> None:
    agent = rig.worker()
    rig.opens(12, agent, title="A change\nghp_" + "a1B2" * 9 + "\x07")
    rig.passes(3)
    rig.opens(13, agent, title="  ")
    rig.passes(15)
    titles = {row["number"]: row["title"] for row in rig.auto.view()["recent"]}
    assert "\n" not in titles[12] and "a1B2" not in titles[12] and titles[13] == "Pull request 13"
    assert rig.log and not any("A change" in line for line in rig.log)


def test_off_the_view_says_what_is_missing_before_it_is_switched_on(rig: Rig) -> None:
    rig.features.update(dict.fromkeys(rig.features, False))
    rig.auto.switched()
    view = rig.auto.view()
    assert (view["on"], view["needs"], view["since"], view["waits"]) == (False, list(REVIEW_AUTO_NEEDS), None, "off")
    rig.features.update(dict.fromkeys(REVIEW_AUTO_NEEDS, True))
    assert rig.auto.view()["waits"] is None


def test_the_bugs_of_one_are_findings_with_its_link(rig: Rig) -> None:
    rig.ends = lambda packet: rig.answers(packet, "The label is lost")
    rig.opens()
    rig.passes(3)
    with rig.store.db.read() as conn:
        rows = [dict(row) for row in conn.execute("SELECT * FROM findings")]
    assert len(rows) == 1 and f"https://github.com/{SLUG}/pull/12" in json.dumps([str(value) for value in rows[0].values()])


def test_a_day_is_the_local_one_whatever_its_length(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TZ", "Europe/Paris")
    time.tzset()
    try:
        after = datetime(2026, 3, 30, 12).timestamp()  # the clock went forward on the 29th
        assert midnight(after) - midnight(after, 1) == 23 * 3600
    finally:
        monkeypatch.undo()
        time.tzset()


def test_its_thread_looks_at_a_wake_and_ends_with_the_bridge(rig: Rig) -> None:
    looked = threading.Event()
    rig.auto.tick = looked.set  # type: ignore[method-assign]
    rig.auto.start()
    try:
        assert looked.wait(10), "the first look is now"
    finally:
        rig.auto.stop()
    rig.auto._thread.join(10)
    assert not rig.auto._thread.is_alive()
