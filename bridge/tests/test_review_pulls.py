"""A session's pull requests as something to review (review_pulls.py): which are offered and in what order, what a reviewer is
given of one, and what makes it stale. Every session, commit and pull request is invented; GitHub is a function."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from test_review_evidence import A, B, BASE, TOKEN, Agent, Rack, git, omitted, rack, template, texts  # noqa: F401
from tldrack import review_evidence as evidence
from tldrack.lead.merge import run_gh
from tldrack.review_evidence import EvidenceRefused, packet_issue
from tldrack.review_pulls import KEPT_SECONDS, REVIEW_PULLS_MAX, PullReviews, PullUnread, pull_of

SLUG = "tide-tools/board"
CHANGE = {"src/rename.ts": BASE.replace("line 20\n", "line twenty\n")}
GREEN = {"name": "unit", "workflowName": "ci", "status": "COMPLETED", "conclusion": "SUCCESS"}
GREEN |= {"startedAt": "2026-12-01T10:00:00Z", "completedAt": "2026-12-01T10:02:05Z"}
RED = {**GREEN, "name": "lint", "conclusion": "FAILURE"}
SKIPPED = {**GREEN, "name": "android", "conclusion": "SKIPPED"}
WAITING = {"name": "slow", "workflowName": "ci", "status": "IN_PROGRESS"}


class GitHub:
    """`gh pr view` and `gh repo view` over what a test says there is."""

    def __init__(self) -> None:
        self.pulls: dict[int, dict] = {}
        self.asked: list[int] = []
        #: What a repository that was renamed is called now, each name that was asked about, and whether it answers that.
        self.renamed: dict[str, str] = {}
        self.names: list[str] = []
        self.knows = True

    def has(self, number: int, head: str, **more) -> None:
        said = {
            "number": number,
            "title": f"Change {number}",
            "body": "It keeps the label.",
            "state": "MERGED",
            "headRefOid": head,
        }
        self.pulls[number] = {**said, "baseRefName": "main", "changedFiles": 1, "statusCheckRollup": [GREEN], **more}

    def __call__(self, argv: list[str], timeout: float) -> tuple[int, str]:
        assert timeout > 0
        if argv[1] == "repo":
            assert argv == ["gh", "repo", "view", argv[3], "--json", "nameWithOwner"]
            self.names.append(argv[3])
            name = self.renamed.get(argv[3], argv[3])
            return (0, json.dumps({"nameWithOwner": name})) if self.knows else (1, "could not connect")
        assert argv[:3] == ["gh", "pr", "view"] and argv[4] == "--repo" and argv[5] in {SLUG, *self.renamed.values()}
        self.asked.append(int(argv[3]))
        pull = self.pulls.get(int(argv[3]))
        return (0, json.dumps(pull)) if pull is not None else (1, "no such pull request")


@pytest.fixture
def github() -> GitHub:
    return GitHub()


@pytest.fixture
def pulls(rack: Rack, github: GitHub) -> PullReviews:  # noqa: F811
    git(rack.repo, "remote", "add", "origin", f"https://github.com/{SLUG}.git")
    git(rack.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    return PullReviews(rack.sources, github)


def link(agent: Agent, number: int, repo: str = SLUG) -> None:
    """What Claude Code writes when it meets a pull request."""
    address = f"https://github.com/{repo}/pull/{number}"
    agent._entry("pr-link", "", prUrl=address, prNumber=number, prRepository=repo)


def created(agent: Agent, number: int, repo: str = SLUG) -> None:
    agent.call("Bash", {"command": "gh pr create --fill"}, f"https://github.com/{repo}/pull/{number}")
    link(agent, number, repo)


def branch(rack: Rack, name: str, files: dict[str, str], *, land: bool = False) -> str:  # noqa: F811
    """A branch cut from main with these files on it, and main checked out again. Its head commit."""
    git(rack.repo, "switch", "-q", "-c", name, "main")
    for path, text in files.items():
        file = rack.repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
    git(rack.repo, "add", "-A")
    git(rack.repo, "commit", "-q", "-m", "A change", at=time.time() - 60)
    head = git(rack.repo, "rev-parse", "HEAD")
    git(rack.repo, "switch", "-q", "main")
    if land:
        git(rack.repo, "merge", "-q", "--no-ff", "-m", "Merge", name)
        git(rack.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    return head


def offered(pulls: PullReviews, lineage: str = A) -> dict:
    return pulls.offer(lineage, lambda _target: None)


def merged_and_moved_on(rack: Rack, github: GitHub) -> tuple[Agent, str]:  # noqa: F811
    """The session that had only its reply to review: its work is merged, it stands on main beside another session, and its last
    turn was opened by a background task that ended."""
    head = branch(rack, "fix/label", {"src/rename.ts": BASE.replace("line 20\n", "line twenty\n")}, land=True)
    a = rack.agent()
    a.ask("Renaming a session must keep its label.")
    a.start("gh pr checks --watch", "bash_1")
    created(a, 12)
    a.say("I will merge it once it is green.")
    a.notified("bash_1")
    a.say("Merged. 35 checks are green.")
    rack.agent("rs-dev-b", B).ask("Work on something else")
    github.has(12, head)
    return a, head


# ── What is offered ───────────────────────────────────────────────────────────────────────────────────────────────


def test_merged_work_can_be_reviewed_where_only_the_reply_was_left(rack: Rack, github: GitHub, pulls: PullReviews) -> None:  # noqa: F811
    a, head = merged_and_moved_on(rack, github)
    offer = rack.offer()
    assert offer["state"] in ("ready", "narrow") and "branch" not in offer
    (pull,) = offered(pulls)["pulls"]
    target = {"lineage": A, "conversation": a.conversation, "turn": "pr-12", "scope": "pull_request", "revision": head}
    assert pull == {
        "target": target,
        "number": 12,
        "title": "Change 12",
        "state": "merged",
        "made": True,
        "base": "main",
        "commits": 1,
        "files": 1,
        "checks": {"passed": 1, "failed": 0, "pending": 0},
        "tasks": 3,
        "leaves_out": [],
        "latest": None,
    }


def test_a_task_that_ended_is_no_claim_and_the_last_request_is(rack: Rack, github: GitHub, pulls: PullReviews) -> None:  # noqa: F811
    merged_and_moved_on(rack, github)
    offer = rack.offer()
    target = offer["target"] if offer["state"] == "ready" else offer["choices"][-1]["target"]
    pinned = rack.pin(target)
    assert [task["text"] for task in pinned.packet["tasks"]] == ["Renaming a session must keep its label."]
    asked = texts(pinned, "request")
    assert asked["The operator's request, the last before this turn"] == "Renaming a session must keep its label."
    assert "bash_1" in asked["The message that opened the turn"]


def test_finished_work_stands_before_a_demonstration_and_its_own_before_what_it_only_read(
    rack: Rack,  # noqa: F811
    github: GitHub,
    pulls: PullReviews,
) -> None:
    a = rack.agent()
    a.ask("Do the work")
    for number, state in ((12, "MERGED"), (13, "OPEN"), (14, "CLOSED")):
        github.has(number, branch(rack, f"b{number}", {f"src/{number}.ts": "x\n"}), state=state)
        created(a, number)
    github.has(3, branch(rack, "b3", {"src/3.ts": "x\n"}))
    link(a, 3)
    link(a, 99, "tide-tools/another")
    a.say("Done.")
    assert [(one["number"], one["state"], one["made"]) for one in offered(pulls)["pulls"]] == [
        (13, "open", True),
        (12, "merged", True),
        (3, "merged", False),
        (14, "closed", True),
    ]
    assert 99 not in github.asked, "another repository's is not asked for"


def test_a_session_at_work_has_its_pull_request_to_review(rack: Rack, github: GitHub, pulls: PullReviews) -> None:  # noqa: F811
    a, _ = merged_and_moved_on(rack, github)
    a.ask("And now the next thing")
    a.row["state"] = "busy"
    assert rack.offer() == {"state": "none", "reason": "busy"}
    assert offered(pulls)["pulls"][0]["number"] == 12


def test_what_cannot_be_reviewed_is_named_with_its_reason(rack: Rack, github: GitHub, pulls: PullReviews) -> None:  # noqa: F811
    a = rack.agent()
    a.ask("Do the work")
    for number in (5, 6):
        link(a, number)
    github.has(6, "ab" * 20)
    said = offered(pulls)
    assert "pulls" not in said
    assert sorted((one["number"], one["reason"]) for one in said["pulls_unread"]) == [(5, "github"), (6, "commits")]


def test_there_is_none_without_a_link_or_a_place_on_github(rack: Rack, github: GitHub) -> None:  # noqa: F811
    a = rack.agent()
    pulls = PullReviews(rack.sources, github)
    assert offered(pulls) == {}, "no turn yet"
    a.ask("Do the work")
    created(a, 12)
    assert offered(pulls) == {}, "no origin"
    git(rack.repo, "remote", "add", "origin", "https://example.com/board.git")
    assert offered(pulls) == {} and github.asked == []
    with pytest.raises(EvidenceRefused) as refused:
        offered(pulls, B)
    assert refused.value.code == "unknown_session"


def test_one_offer_asks_for_a_bounded_number_and_keeps_its_own(rack: Rack, github: GitHub, pulls: PullReviews) -> None:  # noqa: F811
    a = rack.agent()
    a.ask("Read them all")
    created(a, 1)
    for number in range(2, 20):
        link(a, number)
    said = offered(pulls)
    assert len(said["pulls_unread"]) == REVIEW_PULLS_MAX and 1 in github.asked


NEW = "tide-tools/new-board"


def test_a_renamed_repository_is_the_same_one(rack: Rack, github: GitHub, pulls: PullReviews) -> None:  # noqa: F811
    """The checkout has the old name, and `gh pr create` answers with the new one."""
    a = rack.agent()
    a.ask("Do the work")
    github.renamed[SLUG] = NEW
    head = branch(rack, "fix/label", CHANGE)
    github.has(12, head, state="OPEN")
    created(a, 12, NEW)
    (pull,) = offered(pulls)["pulls"]
    assert pull["number"] == 12 and pull["made"]
    assert pulls.collect(pull["target"]).pull == f"https://github.com/{NEW}/pull/12"
    assert pulls.at(rack.sources).opened(A).slug == NEW and github.names == [SLUG], "asked once"
    assert pulls.pin(A, NEW, pulls.look(NEW, 12)).pull == f"https://github.com/{NEW}/pull/12"
    assert pulls.pin(A, SLUG, pulls.look(SLUG, 12)).files == ("src/rename.ts",), "by its old name too"


def test_another_repositorys_pull_request_is_refused(rack: Rack, github: GitHub, pulls: PullReviews) -> None:  # noqa: F811
    a = rack.agent()
    a.ask("Do the work")
    github.has(12, branch(rack, "fix/label", CHANGE))
    created(a, 12, "tide-tools/another")
    assert offered(pulls) == {} and github.names == [SLUG]
    with pytest.raises(PullUnread) as refused:
        pulls.pin(A, "tide-tools/another", pulls.look(SLUG, 12))
    assert refused.value.reason == "other_repository"


def test_a_name_github_does_not_say_is_asked_again(rack: Rack, github: GitHub, pulls: PullReviews) -> None:  # noqa: F811
    a = rack.agent()
    a.ask("Do the work")
    github.renamed[SLUG], github.knows = NEW, False
    created(a, 12, NEW)
    now = [1000.0]
    pulls.clock = lambda: now[0]
    assert pulls.opened(A).unsure and pulls.opened(A).unsure and github.names == [SLUG], "not at each look"
    github.has(12, branch(rack, "fix/label", CHANGE))
    with pytest.raises(PullUnread) as unread:
        pulls.pin(A, NEW, pulls.look(NEW, 12))
    assert unread.value.reason == "github"
    github.knows = True
    now[0] += KEPT_SECONDS
    assert pulls.opened(A).made == {12} and not pulls.opened(A).unsure


def test_one_name_for_all_asks_github_for_none(rack: Rack, github: GitHub, pulls: PullReviews) -> None:  # noqa: F811
    merged_and_moved_on(rack, github)
    pulls.collect(offered(pulls)["pulls"][0]["target"])
    assert github.names == []


# ── What a reviewer gets ──────────────────────────────────────────────────────────────────────────────────────────


def test_the_packet_has_the_request_the_change_and_every_check(rack: Rack, github: GitHub, pulls: PullReviews) -> None:  # noqa: F811
    a, head = merged_and_moved_on(rack, github)
    github.has(12, head, statusCheckRollup=[GREEN, RED, SKIPPED, WAITING])
    a.call("Bash", {"command": "npx vitest run"}, "1 passed", {"stdout": "1 passed"})
    pinned = pulls.collect(offered(pulls)["pulls"][0]["target"])
    packet = pinned.packet
    assert packet_issue(packet) is None and set(pinned.provenance) == {item["id"] for item in packet["evidence"]}
    assert packet["changed_files"] == {"over": "pull_request", "complete": True, "whole_work": False}
    assert [task["id"] for task in packet["tasks"]] == ["correct", "asked", "described"]
    assert texts(pinned, "request") == {"The operator's request": "Renaming a session must keep its label."}
    assert "-line 20\n+line twenty" in texts(pinned, "change")["src/rename.ts"]
    (said,) = texts(pinned, "reply").values()
    assert said == "Change 12\n\nIt keeps the label."
    (checks,) = texts(pinned, "test_result").values()
    assert checks.splitlines() == [
        "skipped: ci / android",
        "passed: ci / unit (2:05)",
        "pending: ci / slow",
        "failed: ci / lint (2:05)",
        f"Read from GitHub, at commit {head}: 1 passed, 1 failed, 1 pending, 1 skipped.",
    ]


def test_with_no_check_on_github_the_sessions_own_runs_are_shown(rack: Rack, github: GitHub, pulls: PullReviews) -> None:  # noqa: F811
    a, head = merged_and_moved_on(rack, github)
    github.has(12, head, statusCheckRollup=[])
    a.call("Bash", {"command": "npx vitest run"}, "1 passed", {"stdout": "1 passed"})
    (pull,) = offered(pulls)["pulls"]
    assert pull["checks"] is None
    pinned = pulls.collect(pull["target"])
    assert list(texts(pinned, "test_result")) == ["npx vitest run"]
    assert ("GitHub's checks of pull request #12", "missing") in omitted(pinned)


def test_documents_go_before_code_when_not_all_of_it_fits(rack: Rack, github: GitHub, pulls: PullReviews) -> None:  # noqa: F811
    line = "a line of text that says very little about anything at all\n"
    files = {f"handbook/{n}.md": line * 1000 for n in range(3)} | {f"src/big{n}.ts": line * 1050 for n in range(3)}
    a = rack.agent()
    a.ask("Write it all")
    created(a, 12)
    github.has(12, branch(rack, "big", files), changedFiles=6)
    (pull,) = offered(pulls)["pulls"]
    left = {item["label"] for item in pull["leaves_out"] if item["reason"] == "too_large"}
    assert left and all(label.startswith("handbook/") for label in left)
    assert pull["files"] == 6
    shown = texts(pulls.collect(pull["target"]), "change")
    assert {f"src/big{n}.ts" for n in range(3)} <= set(shown) and not left & set(shown)


def test_more_files_than_a_packet_has_places_for_are_named(rack: Rack, github: GitHub, pulls: PullReviews) -> None:  # noqa: F811
    a = rack.agent()
    a.ask("Write it all")
    created(a, 12)
    github.has(12, branch(rack, "many", {f"src/{n}.ts": "x\n" * (n + 1) for n in range(80)}), changedFiles=80)
    pinned = pulls.collect(offered(pulls)["pulls"][0]["target"])
    named = {label for label, _reason in omitted(pinned)} | set(texts(pinned, "change"))
    assert {f"src/{n}.ts" for n in range(80)} <= named


def test_no_secret_goes_in_and_a_missing_file_is_a_doubt(rack: Rack, github: GitHub, pulls: PullReviews) -> None:  # noqa: F811
    a = rack.agent()
    a.ask("Do the work")
    created(a, 12)
    head = branch(rack, "leaky", {"src/a.ts": f"const key = '{TOKEN}';\n", ".env": "PASSWORD=hunter2hunter2\n"})
    github.has(12, head, body=f"Uses {TOKEN}", changedFiles=3)
    pinned = pulls.collect(offered(pulls)["pulls"][0]["target"])
    said = json.dumps(pinned.packet)
    assert TOKEN not in said and "hunter2" not in said
    assert pinned.packet["changed_files"]["complete"] is False
    assert (".env", "secret") in omitted(pinned)


@pytest.mark.parametrize("where", ["in git", "ignored by git", "came and went"])
def test_a_copy_of_a_secret_file_under_another_name_never_goes_in(
    rack: Rack,  # noqa: F811
    github: GitHub,
    pulls: PullReviews,
    where: str,
) -> None:
    secret = "PLACE=nowhere-invented-7\n"
    if where != "came and went":
        (rack.repo / ".env").write_text(secret, encoding="utf-8")
    if where == "ignored by git":
        (rack.repo / ".git/info/exclude").write_text(".env\n", encoding="utf-8")
    elif where == "in git":
        git(rack.repo, "add", "-A")
        git(rack.repo, "commit", "-q", "-m", "Keeps", at=time.time() - 90)
        git(rack.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    a = rack.agent()
    a.ask("Do the work")
    created(a, 12)
    git(rack.repo, "switch", "-q", "-c", "copied", "main")
    if where == "came and went":
        (rack.repo / ".env").write_text(secret, encoding="utf-8")
        git(rack.repo, "add", "-A")
        git(rack.repo, "commit", "-q", "-m", "By mistake", at=time.time() - 70)
        git(rack.repo, "rm", "-q", ".env")
    (rack.repo / "settings.txt").write_text(f"# Settings\n{secret}", encoding="utf-8")
    (rack.repo / "plain.txt").write_text("Nothing to hide\n", encoding="utf-8")
    git(rack.repo, "add", "settings.txt", "plain.txt")
    git(rack.repo, "commit", "-q", "-m", "A change", at=time.time() - 60)
    head = git(rack.repo, "rev-parse", "HEAD")
    git(rack.repo, "switch", "-q", "main")
    github.has(12, head, changedFiles=2)
    pinned = pulls.collect(offered(pulls)["pulls"][0]["target"])
    assert "nowhere-invented" not in json.dumps(pinned.packet) and ("settings.txt", "secret") in omitted(pinned)
    assert "Nothing to hide" in json.dumps(pinned.packet)


def test_a_secret_file_that_cannot_be_compared_holds_back_what_may_be_its_copy(
    rack: Rack,  # noqa: F811
    github: GitHub,
    pulls: PullReviews,
    monkeypatch,
) -> None:
    monkeypatch.setattr(evidence, "SECRET_FILES_MAX", 0)
    (rack.repo / ".git/info/exclude").write_text("private/\n", encoding="utf-8")
    (rack.repo / "private").mkdir()
    (rack.repo / "private/.env").write_text("PLACE=nowhere-invented-7\n", encoding="utf-8")
    a = rack.agent()
    a.ask("Do the work")
    created(a, 12)
    files = {"settings.txt": "PLACE=nowhere-invented-7\n", "src/a.ts": "export const one = 1;\n"}
    github.has(12, branch(rack, "copied", files), changedFiles=2)
    pinned = pulls.collect(offered(pulls)["pulls"][0]["target"])
    assert "nowhere-invented" not in json.dumps(pinned.packet) and "src/a.ts" in texts(pinned, "change")


# ── What is refused, and what is stale ────────────────────────────────────────────────────────────────────────────


def test_a_new_head_is_refused_and_makes_a_review_stale(rack: Rack, github: GitHub, pulls: PullReviews) -> None:  # noqa: F811
    a, head = merged_and_moved_on(rack, github)
    target = offered(pulls)["pulls"][0]["target"]
    assert pulls.freshness(target)["state"] == "current"
    a.ask("Thanks")
    a.say("Any time.")
    assert pulls.freshness(target)["state"] == "current", "a later turn moves nothing of a pull request"
    newer = branch(rack, "newer", {"src/x.ts": "x\n"})
    github.has(12, newer)
    assert {**pulls.freshness(target), "checked_at": 0} == {"state": "stale", "checked_at": 0, "moved": "revision", "now": newer}
    with pytest.raises(EvidenceRefused) as refused:
        pulls.collect(target)
    assert (refused.value.code, refused.value.reason) == ("stale_target", "evidence_changed")
    github.pulls.clear()
    assert pulls.freshness(target)["state"] == "unknown"
    with pytest.raises(EvidenceRefused) as refused:
        pulls.collect(target)
    assert refused.value.reason == "evidence_missing"
    del rack.agents[a.name]
    assert pulls.freshness(target)["state"] == "unknown"


def test_a_request_cannot_name_a_pull_request_the_session_does_not_have(rack: Rack, github: GitHub, pulls: PullReviews) -> None:  # noqa: F811
    _, head = merged_and_moved_on(rack, github)
    target = offered(pulls)["pulls"][0]["target"]
    github.has(77, head)
    asked = len(github.asked)
    for wrong in ({"turn": "pr-77"}, {"conversation": "another"}):
        with pytest.raises(EvidenceRefused) as refused:
            pulls.collect({**target, **wrong})
        assert refused.value.code == "stale_target"
    assert len(github.asked) == asked, "GitHub is not asked for it"


@pytest.mark.parametrize("change", [{"headRefOid": "main"}, {"number": True}, {"state": "GONE"}, {"baseRefName": None}])
def test_an_answer_that_is_no_pull_request_is_none(change: dict) -> None:
    good = {"number": 1, "headRefOid": "ab" * 20, "state": "OPEN", "baseRefName": "main"}
    assert pull_of(json.dumps(good)) is not None
    assert pull_of(json.dumps({**good, **change})) is None
    assert pull_of("[]") is None and pull_of("not json") is None


def test_the_runner_of_the_bridge_takes_a_time_limit() -> None:
    """`PullReviews` calls it with two arguments."""
    assert Path(run_gh.__code__.co_filename).name == "merge.py" and run_gh.__code__.co_varnames[:2] == ("argv", "timeout")


# ── For the bridge ────────────────────────────────────────────────────────────────────────────────────────────────


def test_one_the_bridge_knows_for_a_sessions_is_offered_as_its_own(rack: Rack, github: GitHub, pulls: PullReviews) -> None:  # noqa: F811
    """A worker's that `lead ready` opened, or the PR button: the conversation has no word of it."""
    github.has(12, branch(rack, "fix/label", CHANGE), state="OPEN")
    rack.agent().ask("Renaming a session must keep its label.")
    assert offered(pulls) == {}
    pulls.known = lambda row: [f"https://github.com/{SLUG}/pull/12", "https://github.com/tide-tools/other/pull/13"]
    (pull,) = offered(pulls)["pulls"]
    assert (pull["number"], pull["made"]) == (12, True)
    assert pulls.collect(pull["target"]).packet["target"] == pull["target"]


def test_the_bridge_pins_one_the_conversation_never_names(rack: Rack, github: GitHub, pulls: PullReviews) -> None:  # noqa: F811
    head = branch(rack, "fix/label", CHANGE)
    opened = {"createdAt": "2026-12-01T10:00:00Z", "isDraft": True, "headRefName": "fix/label"}
    github.has(12, head, state="OPEN", changedFiles=2, **opened)
    rack.agent().ask("Renaming a session must keep its label.")
    pull = pulls.look(SLUG, 12)
    assert (pull.opened_at, pull.draft, pull.branch) == (1796119200.0, True, "fix/label")
    pinned = pulls.pin(A, SLUG.upper(), pull)
    assert pinned.packet["target"]["revision"] == head and packet_issue(pinned.packet) is None
    assert (pinned.pull, pinned.files, pinned.whole) == (f"https://github.com/{SLUG}/pull/12", ("src/rename.ts",), False)
    with pytest.raises(PullUnread, match="other_repository"):
        pulls.pin(A, "tide-tools/other", pull)
    with pytest.raises(PullUnread, match="github"):
        pulls.look(SLUG, 13)


@pytest.mark.parametrize("command", ["gh pr create --fill", f"gh -R {SLUG} pr create --fill", "cd web && gh pr create -t x"])
def test_what_a_conversation_opened_is_told_from_what_it_met(rack: Rack, pulls: PullReviews, command: str) -> None:  # noqa: F811
    agent = rack.agent()
    agent.ask("Renaming a session must keep its label.")
    agent.call("Bash", {"command": command}, f"https://github.com/{SLUG}/pull/12")
    agent.call("Bash", {"command": "gh pr view 11"}, f"https://github.com/{SLUG}/pull/11")
    link(agent, 11)
    link(agent, 12)
    opened = pulls.opened(A)
    assert (opened.slug, opened.made, opened.linked) == (SLUG, {12}, {11, 12})


@pytest.mark.parametrize(
    ("checks", "has"), [([WAITING], True), ([WAITING, SKIPPED], True), ([WAITING, GREEN], False), ([], True)]
)
def test_the_sessions_own_runs_are_the_proof_while_no_check_has_ended(
    rack: Rack,  # noqa: F811
    github: GitHub,
    pulls: PullReviews,
    checks: list,
    has: bool,
) -> None:
    github.has(12, branch(rack, "fix/label", CHANGE), state="OPEN", statusCheckRollup=checks)
    agent = rack.agent()
    agent.ask("Renaming a session must keep its label.")
    agent.call("Bash", {"command": "pytest -q tests"}, "9 passed in 0.10s", {"stdout": "9 passed in 0.10s"})
    pinned = pulls.pin(A, SLUG, pulls.look(SLUG, 12))
    assert any("9 passed" in text for text in texts(pinned, "test_result").values()) is has
