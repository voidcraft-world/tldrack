"""A fix job that finishes by itself (fixes/finish.py, finishes.py, own_checks.py): it merges, resolves and closes with no press
when everything holds, each thing that is missing keeps it waiting and says why, a bridge that is killed at any moment merges
nothing twice and resolves nothing unproven, and only the operator can ask for it.

GitHub is a stand-in that remembers what it was asked. No test asks the real one, starts an agent or calls a model."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import test_fixes_engine
from test_findings import agent, report
from test_fixes_store import BOX, PULL, lineage_of, problems, refusal
from test_playbook_engine import Killed

from tldrack import rack_db
from tldrack.findings import (
    FindingDecision,
    FindingDetailRead,
    FindingLink,
    FindingProblems,
    FindingRefused,
    FindingStore,
)
from tldrack.fixes import finish, wire
from tldrack.fixes.engine import FIRST_LINE
from tldrack.fixes.finish import FixFinisher, Turn
from tldrack.fixes.finish import Rack as FinishRack
from tldrack.fixes.finishes import FixFinishes
from tldrack.fixes.landed import LANDED, LAST_PAUSE, OPEN
from tldrack.fixes.own_checks import Changed, decides
from tldrack.fixes.store import Asked, note_finish
from tldrack.pane_typist import RACK_TAGS
from tldrack.rack_db import RackDb

ONE, TWO, TIP = "1" * 40, "2" * 40, "f" * 40
SLUG = "sample-org/recipe-box"
GREEN = [{"name": "tests", "status": "COMPLETED", "conclusion": "SUCCESS"}]
RED = [{"name": "tests", "status": "COMPLETED", "conclusion": "FAILURE"}]
RUNNING = [{"name": "tests", "status": "IN_PROGRESS"}]
WORKFLOW = "jobs:\n  steps:\n    - run: python3 tasks/verify.py  # not docs/notes.md\n"


def history(path: Path, finding: str) -> tuple:
    """Newest first."""
    return FindingStore(RackDb(path)).detail(FindingDetailRead(finding)).history


def rev(path: Path, finding: str) -> int:
    return history(path, finding)[0]["rev"]


class World(test_fixes_engine.World):
    """The engine's world, with a GitHub and the turns of the sessions."""

    def __init__(self, path: Path) -> None:
        self.pulls: dict[str, dict[str, Any]] = {}
        self.turn: dict[str, Turn] = {}
        self.typed: list[tuple[str, str]] = []
        self.gh_calls: list[list[str]] = []
        self.merges: list[str] = []
        self.files: list[list[str | None]] = [["modified", "src/recipe.py", None]]
        self.history: list[dict] | None = [{"mergedAt": "x", "statusCheckRollup": GREEN}]
        self.merge_says: tuple[int, str] | None = None
        self.on_github = True
        self.deaf: Callable[[list[str]], bool] = lambda _argv: False
        self.during: Callable[[list[str]], None] = lambda _argv: None
        self.landed_says: str | None = None
        super().__init__(path)

    def bridge(self) -> None:
        super().bridge()
        self.store = self.engine.store = replace(self.store, clock=self.clock)
        self.finishes = FixFinishes(self.store)
        rack = FinishRack(
            sessions=self.sessions,
            turn=lambda session: self.turn.get(session, Turn(None, None)),
            gh=self.gh,
            git=self.git,
            slug=lambda repository: SLUG if repository == BOX and self.on_github else None,
            root=lambda _repository: "/srv/recipe-box",
            landed=self.landed,
            tell=lambda _conn, session, _lineage, line: self.typed.append((session, line)),
            close=self.engine.close_sessions,
            on=lambda: self.on,
            changed=self.note_change,
            log=self.logged.append,
        )
        self.finisher = FixFinisher(self.finishes, rack, monotonic=self.clock)

    # ── GitHub ──

    def gh(self, argv: list[str], _seconds: float) -> tuple[int, str]:
        self.gh_calls.append(argv)
        self.during(argv)
        if self.deaf(argv):
            return 1, "HTTP 502: Bad Gateway"
        what = argv[1:3]
        if what == ["repo", "view"]:
            return 0, json.dumps({"defaultBranchRef": {"name": "main"}, "squashMergeAllowed": True})
        if what == ["pr", "list"]:
            return (1, "no answer") if self.history is None else (0, json.dumps(self.history))
        if what == ["pr", "merge"]:
            return self.merge(argv)
        if argv[1] == "api":
            return 0, "".join(json.dumps(one) + "\n" for one in self.files)
        assert what == ["pr", "view"] and argv[4:6] == ["--repo", SLUG], argv
        pull = self.pulls.get(argv[3])
        if pull is None:
            return 1, "could not resolve to a PullRequest"
        return 0, json.dumps({name: pull[name] for name in argv[argv.index("--json") + 1].split(",") if name in pull})

    def merge(self, argv: list[str]) -> tuple[int, str]:
        assert "--admin" not in argv and "--auto" not in argv
        pull = self.pulls[argv[3]]
        if self.kill_at == "before the merge is sent":
            raise Killed
        self.merges.append(argv[3])
        assert pull["state"] == "OPEN", "a merge that was sent twice"
        if self.merge_says is not None and not self.merge_says[1].startswith("landed, "):
            return self.merge_says
        assert argv[argv.index("--match-head-commit") + 1] == pull["headRefOid"]
        pull.update(state="MERGED", mergeCommit={"oid": "c" * 40})
        if self.kill_at == "after the merge was sent":
            raise Killed
        return self.merge_says or (0, "")

    def git(self, argv: list[str]) -> tuple[int, str]:
        what = argv[3]
        if what == "rev-parse":
            return 0, TIP
        if what == "ls-tree":
            return 0, ".github/workflows/ci.yml"
        return 0, WORKFLOW if what == "grep" else ""

    def landed(self, link: str) -> str:
        if self.kill_at == "before the merge is proven":
            raise Killed
        if "/commit/" in link:
            return self.landed_says or "landed"
        merged = self.pulls[link.rpartition("/")[2]]["state"] == "MERGED"
        return self.landed_says or ("landed" if merged else "open")

    def pull(self, number: int, branch: str, head: str = ONE, **changes) -> dict[str, Any]:
        made = {
            "number": number,
            "url": f"https://github.com/{SLUG}/pull/{number}",
            "state": "OPEN",
            "isDraft": False,
            "headRefName": branch,
            "baseRefName": "main",
            "headRefOid": head,
            "mergeable": "MERGEABLE",
            "mergeStateStatus": "CLEAN",
            "statusCheckRollup": GREEN,
            "mergeCommit": None,
            "isCrossRepository": False,
            "changedFiles": len(self.files),
            **changes,
        }
        self.pulls[str(number)] = made
        return made

    # ── What the operator and the agents do ──

    def started(self, *, finish: bool = True, press: str = "press-000001", finding: str | None = None) -> str:
        """A job whose session works."""
        subject = finding or problems(self.path)[0]
        (one,) = self.store.start(press, [Asked(subject, 1, BOX)], [BOX], finish=finish).subjects
        assert one.job is not None
        self.advance()
        self.advance()
        return one.job["id"]

    def says_ready(self, job: str, link: str = PULL) -> None:
        self.clock.now += 1
        known = self.job(job)
        self.finisher.ready(known["lineage"], known["session"] or "", link)

    def says_fixed_by(self, job: str, link: str) -> None:
        self.clock.now += 1
        known = self.job(job)
        self.finisher.ready_with_commit(known["lineage"], known["session"] or "", link, "Its servings stay")

    def turn_ends(self, job: str, *, open_work: bool | None = False) -> None:
        self.clock.now += 1
        self.turns(job, "free")
        self.turn[self.job(job)["session"] or ""] = Turn(self.clock.now, open_work)

    def ready(self, **more) -> str:
        """A job that is ready with its own pull request, and whose turn has no ⚠️."""
        job = self.started(**more)
        self.pull(12, job)
        self.says_ready(job)
        self.turn_ends(job)
        return job

    # ── What came of it ──

    def looks(self, seconds: float = 0) -> None:
        self.clock.now += seconds
        self.finisher.advance()

    def dies(self, at: str) -> None:
        self.kill_at = at
        with pytest.raises(Killed):
            self.finisher.advance()
        self.kill_at = None
        self.bridge()

    def waits(self, job: str) -> str | None:
        said = self.job(job)["finish"]
        assert said is not None
        return said["waits"]

    def standing(self, job: str) -> str:
        with RackDb(self.path).read() as conn:
            return FindingProblems(conn).standing(self.job(job)["subject"])

    def events(self, job: str) -> list[str]:
        with RackDb(self.path).read() as conn:
            rows = conn.execute("SELECT event FROM fix_finish_moves WHERE job = ? ORDER BY n", (self.job(job)["seq"],))
            return [row["event"] for row in rows]

    def decided(self, job: str) -> list[dict]:
        return [dict(entry) for entry in history(self.path, self.job(job)["subject"]) if entry["kind"] == "decided"]


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path / "rack.sqlite")


def finished(world: World, job: str) -> None:
    """Merged once, resolved once and closed, and no more is asked of GitHub."""
    assert world.merges == ["12"] and world.standing(job) == "resolved"
    assert len(world.decided(job)) == 1
    assert world.job(job)["finish"]["waits"] is None and world.job(job)["finish"]["resolved_at"] is not None
    assert world.closed == [world.job(job)["session"]] and world.finishes.open() == []
    asked = len(world.gh_calls)
    world.looks(3600)
    assert len(world.gh_calls) == asked


# ── With no press in between ─────────────────────────────────────────────────────────────────────────────────────


def test_a_job_merges_resolves_and_closes_by_itself(world):
    job = world.ready()
    asked_at = world.job(job)["finish"]["asked_at"]
    world.looks()
    finished(world, job)
    (entry,) = world.decided(job)
    assert (entry["decision"], entry["reason"], entry["by_itself"]) == ("resolve", PULL, {"job": job, "asked_at": asked_at})
    assert world.events(job) == ["asked", "ready", "sent", "taken", "merged", "resolved", "closed"]
    (merge,) = [argv for argv in world.gh_calls if argv[1:3] == ["pr", "merge"]]
    assert merge[merge.index("--match-head-commit") + 1] == ONE and merge[3:6] == ["12", "--repo", SLUG]
    assert world.changed and world.logged == []


def test_ready_said_after_the_merge_moves_nothing(world):
    job = world.ready()
    world.looks()
    before, events = world.job(job)["finish"], world.events(job)
    world.pull(12, job, head=TWO)
    world.says_ready(job)
    assert (world.job(job)["finish"], world.events(job)) == (before, events)
    finished(world, job)


def test_a_problem_that_is_resolved_is_not_resolved_again(world):
    job = world.ready()
    world.looks()
    subject = world.job(job)["subject"]
    with pytest.raises(FindingRefused, match="does not apply") as refused, RackDb(world.path).write() as conn:
        FindingStore(RackDb(world.path)).resolve_in(conn, subject, PULL, {"by_itself": {"job": job, "asked_at": 1}})
    assert refused.value.code == "bad_transition" and len(world.decided(job)) == 1


def test_a_job_that_nobody_asked_to_finish_ends_in_its_pull_request(world):
    job = world.ready(finish=False)
    world.gh_calls.clear()
    world.looks(3600)
    assert world.gh_calls == [] and world.job(job)["finish"] is None and world.standing(job) == "fix_waits"


def test_it_can_be_asked_for_once_the_job_is_ready(world):
    job = world.ready(finish=False)
    world.finishes.want(job, True)
    world.looks()
    finished(world, job)


def test_a_session_that_is_gone_after_its_turn_was_judged_holds_nothing_up(world):
    job = world.ready()
    world.closes_by_hand(job)
    world.looks()
    assert world.merges == ["12"] and world.standing(job) == "resolved" and world.closed == []


def test_a_repository_without_checks_has_only_the_verdict(world):
    job = world.ready()
    world.history = [{"mergedAt": "x", "statusCheckRollup": []}]
    world.pulls["12"]["statusCheckRollup"] = []
    assert world.finisher.checks([BOX, "tide-table-4567cdef"]) == [
        {"repository": BOX, "checks": False},
        {"repository": "tide-table-4567cdef", "checks": None},
    ]
    world.looks()
    finished(world, job)


# ── Each thing that must hold ────────────────────────────────────────────────────────────────────────────────────


def pull(**changes) -> Callable[[World, str], None]:
    return lambda world, _job: world.pulls["12"].update(changes)


def files(*names: str, status: str = "modified") -> Callable[[World, str], None]:
    def change(world: World, _job: str) -> None:
        world.files = [["modified", "src/recipe.py", None], *([status, name, None] for name in names)]
        world.pulls["12"]["changedFiles"] = len(world.files)

    return change


def decides_on(decision: str) -> Callable[[World, str], None]:
    def press(world: World, job: str) -> None:
        store = FindingStore(RackDb(world.path), clock=world.clock)
        subject = world.job(job)["subject"]
        store.transition(FindingDecision(decision, subject, rev(world.path, subject), "It is known"))

    return press


def another_fix(world: World, job: str) -> None:
    store, subject = FindingStore(RackDb(world.path), clock=world.clock), world.job(job)["subject"]
    world.clock.now += 1
    store.link(FindingLink(subject, rev(world.path, subject), "fix", PULL.replace("12", "99")))


def turn(ended_at: float | None, open_work: bool | None) -> Callable[[World, str], None]:
    return lambda world, job: world.turn.update({world.job(job)["session"] or "": Turn(ended_at, open_work)})


def unreadable_files(world: World, _job: str) -> None:
    world.pulls["12"]["changedFiles"] = 3001


def came_back(world: World, job: str) -> None:
    decides_on("resolve")(world, job)
    world.clock.now += 60
    repeated(world, job)


def git_fails(*verbs: str) -> Callable[[World, str], None]:
    """These words of git fail, and the merged pull requests have commits for it to read."""

    def fail(world: World, _job: str) -> None:
        git = world.finisher.rack.git
        world.history = [{"mergeCommit": {"oid": "c" * 40}, "statusCheckRollup": GREEN}]
        world.finisher.rack = replace(world.finisher.rack, git=lambda argv: (128, "") if argv[3] in verbs else git(argv))

    return fail


def moves_between_two_reads(world: World, _job: str) -> None:
    """Pushed to after its checks were read and before its files are."""
    world.during = lambda argv: world.pulls["12"].update(headRefOid=TWO) if "isCrossRepository" in argv[-1] else None


#: What is missing, and the one word for it: at least one for each row of finish.py § WHAT MUST HOLD.
MISSING: list[tuple[str, Callable[[World, str], None], str]] = [
    ("1 the operator dismissed the problem", decides_on("dismiss"), "decided"),
    ("1 it waits with another fix", another_fix, "other_fix"),
    ("1 it was resolved and came back", came_back, "came_back"),
    ("2 it comes from another branch", pull(headRefName="somebody-elses"), "not_own"),
    ("2 it goes into another branch", pull(baseRefName="release"), "not_own"),
    ("2 a fork has a branch of that name", pull(isCrossRepository=True), "not_own"),
    ("2 the repository is not on GitHub", lambda world, _job: setattr(world, "on_github", False), "github"),
    (
        "2 it is of another repository",
        lambda w, _j: setattr(w.finisher, "rack", replace(w.finisher.rack, slug=lambda _r: "a/b")),
        "not_own",
    ),
    ("3 it was pushed to since", pull(headRefOid=TWO), "pushed"),
    ("3 it is pushed to while it is read", moves_between_two_reads, "pushed"),
    ("4 the turn runs", lambda world, job: world.turns(job, "busy"), "turn"),
    ("4 a question is open", lambda world, job: world.turns(job, "attention"), "asks"),
    ("4 the turn has a warning", lambda world, job: world.turn_ends(job, open_work=True), "flagged"),
    ("4 nothing judged the turn", lambda world, job: world.turn_ends(job, open_work=None), "no_checkmark"),
    ("4 nobody knows when the turn ended", turn(None, False), "no_checkmark"),
    ("4 the verdict is of a turn before", turn(1.0, False), "no_checkmark"),
    ("4 the warning is of a turn before", turn(1.0, True), "no_checkmark"),
    ("5 the checks run", pull(statusCheckRollup=RUNNING), "checks"),
    ("5 a required check runs", pull(statusCheckRollup=RUNNING, mergeStateStatus="BLOCKED"), "checks"),
    ("5 they never started", pull(statusCheckRollup=[]), "never_started"),
    (
        "5 nobody can say whether there are any",
        lambda w, j: (pull(statusCheckRollup=[])(w, j), setattr(w, "history", None)),
        "github",
    ),
    ("6 it changes a workflow", files(".github/workflows/ci.yml"), "own_checks"),
    ("6 it changes what a workflow runs", files("tasks/verify.py"), "own_checks"),
    ("6 it takes a test away", files("tests/test_recipe.py", status="removed"), "own_checks"),
    ("6 not every file could be read", unreadable_files, "github"),
    ("6 the workflows cannot be read", git_fails("ls-tree"), "github"),
    ("6 how the repository merges cannot be read", git_fails("rev-list"), "github"),
    ("7 it is a draft", pull(isDraft=True), "draft"),
    ("7 it was closed", pull(state="CLOSED"), "closed"),
    ("7 it was merged at another commit", pull(state="MERGED", headRefOid=TWO), "merged"),
    ("7 a review is missing", pull(mergeStateStatus="BLOCKED"), "blocked"),
    ("7 GitHub works it out", pull(mergeable="UNKNOWN"), "checks"),
    ("7 GitHub answers something else", lambda w, _j: w.pulls["12"].pop("isCrossRepository"), "github"),
    ("7 GitHub does not answer", lambda world, _job: setattr(world, "deaf", lambda _argv: True), "github"),
]


@pytest.mark.parametrize(("missing", "why"), [row[1:] for row in MISSING], ids=[row[0] for row in MISSING])
def test_whatever_is_missing_keeps_it_waiting_and_says_so(world, missing, why):
    job = world.ready()
    missing(world, job)
    before = world.decided(job)
    world.looks()
    world.looks(3600)
    assert (world.waits(job), world.merges, world.typed, world.closed) == (why, [], [], [])
    assert world.job(job)["state"] == "ready" and world.decided(job) == before


def test_a_commit_that_nobody_could_read_needs_another_ready(world):
    job = world.started()
    world.pull(12, job)
    world.deaf = lambda _argv: True
    world.says_ready(job)
    world.turn_ends(job)
    world.deaf = lambda _argv: False
    world.looks()
    assert (world.waits(job), world.merges) == ("head_unknown", [])
    world.says_ready(job)
    world.turn_ends(job)
    world.looks()
    finished(world, job)


def test_a_push_needs_another_ready_and_another_verdict(world):
    job = world.ready()
    world.pulls["12"]["headRefOid"] = TWO
    world.looks()
    assert world.waits(job) == "pushed"
    world.says_ready(job)
    assert world.waits(job) is None
    world.looks()
    assert (world.waits(job), world.merges) == ("no_checkmark", [])
    world.turn_ends(job)
    world.looks()
    finished(world, job)


def test_the_words_that_no_row_reaches_are_after_the_merge_or_of_a_repair():
    after = {"merging", "repairing", "not_ready_again", "gave_up", "refused", "failing", "conflict", "head_unknown"}
    after |= {"came_back", "grouped", "new_report", "full"}
    words = {*wire.FIX_WAITS_ITSELF, *wire.FIX_WAITS_OPERATOR}
    assert {row[2] for row in MISSING} | after == words
    assert set(finish._WAITS.values()) <= words and set(finish._FINAL) <= words


@pytest.mark.parametrize(
    ("path", "status", "yes"),
    [
        (".github/CODEOWNERS", "modified", True),
        ("scripts/check.py", "modified", True),
        ("app/scripts/lint/rules.mjs", "added", True),
        ("app/package.json", "modified", True),
        ("tests/conftest.py", "added", True),
        ("tests/size-baseline.json", "modified", True),
        ("tsconfig.app.json", "modified", True),
        ("tasks/verify.py", "modified", True),
        ("app/tasks/verify.py", "modified", True),
        ("docs/notes.md", "modified", False),
        ("src/recipe.py", "modified", False),
        ("src/scripting.py", "modified", False),
        ("tests/test_recipe.py", "modified", False),
        ("tests/test_recipe.py", "added", False),
        ("app/recipe.test.ts", "removed", True),
        ("src/recipe.py", "removed", False),
    ],
)
def test_what_its_own_checks_take_their_verdict_from(path, status, yes):
    assert decides([Changed("modified", "src/other.py"), Changed(status, path)], WORKFLOW) is yes


def test_a_file_that_is_renamed_is_both_of_its_names():
    assert decides([Changed("renamed", "docs/old.txt", ".github/workflows/ci.yml")], "")
    assert decides([Changed("renamed", "notes/recipe.py", "tests/test_recipe.py")], "")
    assert not decides([Changed("renamed", "src/new.py", "src/old.py")], "")


# ── A repair ─────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("broken", "whole", "why"),
    [
        ({"statusCheckRollup": RED}, {"statusCheckRollup": GREEN}, "failing"),
        (
            {"statusCheckRollup": RED, "mergeStateStatus": "BLOCKED"},
            {"statusCheckRollup": GREEN, "mergeStateStatus": "CLEAN"},
            "failing",
        ),
        ({"mergeable": "CONFLICTING"}, {"mergeable": "MERGEABLE"}, "conflict"),
        ({"mergeStateStatus": "BEHIND"}, {"mergeStateStatus": "CLEAN"}, "conflict"),
    ],
)
def test_its_agent_is_asked_to_repair_and_then_it_merges(world, broken, whole, why):
    job = world.ready()
    world.pulls["12"].update(broken)
    world.looks()
    assert (world.waits(job), world.typed) == ("repairing", [(world.job(job)["session"], finish.REPAIR_LINES[why])])
    world.turns(job, "busy")
    world.looks(3600)
    assert (world.waits(job), len(world.typed)) == ("repairing", 1)
    world.pulls["12"].update({**whole, "headRefOid": TWO})
    world.says_ready(job)
    world.turn_ends(job)
    world.looks()
    finished(world, job)
    assert world.job(job)["finish"]["repairs"] == 1


def test_it_is_asked_twice_and_then_it_is_the_operators(world):
    job = world.ready()
    world.pulls["12"]["statusCheckRollup"] = RED
    for _ in range(3):
        world.looks()
        world.says_ready(job)
        world.turn_ends(job)
    world.looks(3600)
    assert (world.waits(job), len(world.typed), world.merges) == ("gave_up", wire.FIX_REPAIRS_MAX, [])
    # Taken away and asked for again, it is still the same job.
    world.finishes.want(job, False)
    world.finishes.want(job, True)
    world.looks()
    assert (world.waits(job), len(world.typed)) == ("gave_up", 2)


def test_with_its_session_gone_nobody_repairs(world):
    job = world.ready()
    world.closes_by_hand(job)
    world.pulls["12"]["statusCheckRollup"] = RED
    world.looks()
    assert (world.waits(job), world.typed) == ("failing", [])


def test_with_its_session_closed_after_it_was_asked_nobody_repairs(world):
    job = world.ready()
    world.pulls["12"]["statusCheckRollup"] = RED
    world.looks()
    assert world.waits(job) == "repairing"
    world.closes_by_hand(job)
    world.looks()
    assert (world.waits(job), len(world.typed), world.merges) == ("failing", 1, [])


def test_a_job_that_was_taken_back_meanwhile_is_not_asked_to_repair(world):
    job = world.ready()
    world.pulls["12"]["statusCheckRollup"] = RED
    world.during = lambda argv: world.finishes.want(job, False) if argv[1:3] == ["pr", "view"] else None
    world.looks()
    assert (world.typed, world.job(job)["finish"]) == ([], None)


def test_an_agent_that_repairs_nothing_is_the_operators(world):
    job = world.ready()
    world.pulls["12"]["statusCheckRollup"] = RED
    world.looks()
    world.looks(finish.REPAIR_SECONDS / 2)
    assert world.waits(job) == "repairing"  # its line may not be typed yet
    world.turn_ends(job)
    world.pulls["12"]["statusCheckRollup"] = GREEN
    world.looks()
    assert (world.waits(job), world.merges) == ("not_ready_again", [])


def test_a_repair_line_is_the_racks_and_says_nothing_of_the_problem():
    assert set(finish.REPAIR_LINES) == {"failing", "conflict"}
    for line in finish.REPAIR_LINES.values():
        assert line.startswith("<rack-fix") and any(line.startswith(tag) for tag in RACK_TAGS) and "\n" not in line
        assert "tldrack fix ready" in line and "Never merge" in line
    assert FIRST_LINE.startswith("<rack-fix")


def test_a_line_that_cannot_be_queued_counts_no_repair(world):
    job = world.ready()
    world.pulls["12"]["statusCheckRollup"] = RED

    def fails(*_told) -> None:
        raise sqlite3.OperationalError("disk I/O error")

    tell, world.finisher.rack = world.finisher.rack, replace(world.finisher.rack, tell=fails)
    world.looks()
    assert world.job(job)["finish"]["repairs"] == 0 and "OperationalError" in world.logged[0]
    world.finisher.rack = tell
    world.looks(60)
    assert (world.waits(job), world.job(job)["finish"]["repairs"], len(world.typed)) == ("repairing", 1, 1)


# ── Killed at any moment ─────────────────────────────────────────────────────────────────────────────────────────


def test_killed_before_the_merge_was_sent_it_is_sent_once(world):
    job = world.ready()
    world.dies("before the merge is sent")
    assert (world.waits(job), world.merges, world.standing(job)) == ("merging", [], "fix_waits")
    world.looks()
    assert world.merges == []  # nobody knows yet that it was not sent
    world.looks(finish.LAG_SECONDS)
    finished(world, job)


def test_killed_after_the_merge_was_sent_it_is_not_sent_again(world):
    job = world.ready()
    world.dies("after the merge was sent")
    assert (world.merges, world.standing(job)) == (["12"], "fix_waits")
    world.looks()
    finished(world, job)


def test_killed_before_the_merge_is_proven_nothing_is_resolved(world):
    job = world.ready()
    world.dies("before the merge is proven")
    assert (world.merges, world.standing(job), world.decided(job)) == (["12"], "fix_waits", [])
    world.looks()
    finished(world, job)


@pytest.mark.parametrize("step", ["settle", "closed"])
def test_killed_after_the_proof_it_resolves_once(world, monkeypatch, step):
    job = world.ready()

    def dies(*_asked) -> None:
        raise Killed

    with monkeypatch.context() as patch:
        patch.setattr(FixFinishes, step, dies)
        with pytest.raises(Killed):
            world.looks()
    world.bridge()
    world.looks()
    finished(world, job)


def test_an_answer_that_was_lost_after_it_merged_is_no_second_merge(world):
    job = world.ready()
    world.merge_says = (1, "landed, but HTTP 502: Bad Gateway")
    world.looks()
    finished(world, job)


def test_a_read_that_lags_behind_the_merge_is_waited_for(world):
    job = world.ready()
    world.merge_says = (1, "landed, but HTTP 502: Bad Gateway")
    pulls = world.pulls["12"]
    stale = dict(pulls)
    world.deaf = lambda argv: argv[1:3] == ["pr", "view"] and pulls["state"] == "MERGED"
    world.looks()
    assert (world.waits(job), world.merges) == ("merging", ["12"])
    world.deaf = lambda _argv: False
    world.pulls["12"] = stale
    world.looks(20)
    assert (world.waits(job), world.merges) == ("merging", ["12"])
    world.pulls["12"] = pulls
    world.looks(20)
    finished(world, job)


def test_a_merge_that_was_given_up_and_landed_after_all_is_proven_and_not_sent_again(world):
    job = world.ready()
    world.merge_says = (1, "landed, but HTTP 502: Bad Gateway")
    merged = world.pulls["12"]
    stale = dict(merged)
    world.deaf = lambda argv: argv[1:3] == ["pr", "view"] and merged["state"] == "MERGED"
    world.looks()
    world.deaf = lambda _argv: False
    world.pulls["12"] = {**stale, "statusCheckRollup": RUNNING}
    world.looks(20)
    world.looks(finish.LAG_SECONDS + 1)
    assert (world.waits(job), world.merges) == ("checks", ["12"])
    world.pulls["12"] = merged
    world.looks(3600)
    finished(world, job)


def test_a_sent_merge_is_asked_about_at_a_pace_and_an_answer_is_waited_for(world):
    job = world.ready()
    world.dies("after the merge was sent")
    world.deaf = lambda _argv: True
    world.looks()
    assert (world.waits(job), world.merges) == ("merging", ["12"])
    asked = len(world.gh_calls)
    world.looks()
    assert len(world.gh_calls) == asked
    world.deaf = lambda _argv: False
    world.looks(3600)
    finished(world, job)


def test_what_somebody_merged_at_another_commit_is_the_operators(world):
    job = world.ready()
    world.dies("before the merge is sent")
    world.pulls["12"].update(state="MERGED", headRefOid=TWO)
    world.looks()
    world.looks(3600)
    assert (world.waits(job), world.merges, world.standing(job)) == ("merged", [], "fix_waits")


# ── Merged by hand ───────────────────────────────────────────────────────────────────────────────────────────────


def by_hand(world: World, **more) -> None:
    world.pulls["12"].update(state="MERGED", mergeCommit={"oid": "c" * 40}, **more)


def finished_after_a_merge_by_hand(world: World, job: str) -> None:
    """Resolved once and closed. No merge was sent, and no more is asked of GitHub."""
    assert (world.merges, world.standing(job), world.closed) == ([], "resolved", [world.job(job)["session"]])
    assert world.events(job)[-3:] == ["merged", "resolved", "closed"] and "sent" not in world.events(job)
    said = world.job(job)["finish"]
    assert said["waits"] is None and said["merged_at"] is not None and said["resolved_at"] is not None
    assert world.finishes.open() == []


@pytest.mark.parametrize("finish", [False, True])
def test_an_existing_fix_resolves_and_closes_after_the_turn_even_across_restart(world, finish):
    job = world.started(finish=finish)
    world.pull(12, "earlier-change")
    by_hand(world)
    world.says_ready(job)
    world.looks()
    assert (world.standing(job), world.closed) == ("fix_waits", [])
    world.bridge()
    world.turn_ends(job)
    world.looks()
    finished_after_a_merge_by_hand(world, job)
    world.says_ready(job)
    world.looks()
    assert len(world.decided(job)) == 1 and len(world.closed) == 1


@pytest.mark.parametrize("repaired", [True, False], ids=["repaired before it landed", "landed with the bug"])
def test_a_problem_of_a_pull_request_waits_for_it_and_ends_in_it_when_that_repaired_it(world, repaired):
    """FIX on a reviewer's finding of an open pull request, to the end: held, started at the merge, and resolved by that pull
    request or by one of the job's own."""
    world.pull(12, "earlier-change", head=TWO)
    world.github = {PULL: OPEN}
    found, job = test_fixes_engine.fix_of(world, test_fixes_engine.reviewer(PULL))
    test_fixes_engine.looks(world)
    world.looks()
    assert (world.job(job)["held"], world.gh_calls, world.starts) == ("pull_open", [], [])
    by_hand(world)
    world.github[PULL] = LANDED
    test_fixes_engine.looks(world, LAST_PAUSE)
    world.advance()
    assert world.job(job)["state"] == "working"
    if repaired:
        world.says_ready(job)
        world.turn_ends(job)
        world.looks()
        finished_after_a_merge_by_hand(world, job)
        assert history(world.path, found)[0]["reason"] == PULL
        return
    world.pull(13, job)
    world.says_ready(job, PULL.replace("/12", "/13"))
    world.turn_ends(job)
    world.looks()
    assert (world.standing(job), world.merges) == ("fix_waits", [])  # as of any job that nobody asked to finish


def test_an_existing_fix_needs_proof_on_the_default_branch(world):
    job = world.started(finish=False)
    world.pull(12, "earlier-change")
    by_hand(world)
    world.says_ready(job)
    world.turn_ends(job)
    world.landed_says = "unknown"
    world.looks()
    assert (world.standing(job), world.closed, world.merges) == ("fix_waits", [], [])
    world.landed_says = "landed"
    world.looks(3600)
    finished_after_a_merge_by_hand(world, job)


@pytest.mark.parametrize(
    "change",
    [
        {"state": "OPEN"},
        {"baseRefName": "release"},
        {"headRefOid": TWO},
        {"isCrossRepository": True},
    ],
)
def test_existing_fix_verification_cannot_merge_repair_or_accept_a_different_pr(world, change):
    job = world.started(finish=False)
    pull = world.pull(12, job)
    by_hand(world)
    world.says_ready(job)
    pull.update(change)
    world.turn_ends(job)
    world.looks()
    assert (world.standing(job), world.closed, world.merges, world.typed) == ("fix_waits", [], [], [])


COMMIT = f"https://github.com/{SLUG}/commit/{ONE}"


@pytest.mark.parametrize("finish", [False, True])
def test_a_commit_that_fixed_it_resolves_and_closes_after_the_turn_even_across_restart(world, finish):
    job = world.started(finish=finish)
    world.says_fixed_by(job, COMMIT)
    world.looks()
    assert (world.standing(job), world.waits(job), world.closed) == ("fix_waits", "turn", [])
    world.bridge()
    world.turn_ends(job)
    world.looks()
    finished_after_a_merge_by_hand(world, job)
    assert world.job(job)["proof"] == "Its servings stay"
    assert not any(argv[1:3] == ["pr", "view"] for argv in world.gh_calls)
    world.says_fixed_by(job, COMMIT)
    world.looks()
    assert len(world.decided(job)) == 1 and len(world.closed) == 1


@pytest.mark.parametrize(
    ("link", "says", "on_github", "code"),
    [
        (COMMIT, "open", True, "not_landed"),
        (COMMIT, "unknown", True, "not_landed"),
        (COMMIT, "landed", False, "not_landed"),
        (COMMIT.replace(SLUG, "sample-org/tide-table"), "landed", True, "not_landed"),
        (COMMIT.replace(SLUG, f"{SLUG}-2"), "landed", True, "not_landed"),
        (COMMIT[:-1], "landed", True, "not_a_commit"),
        (PULL, "landed", True, "not_a_commit"),
    ],
)
def test_a_commit_is_taken_only_once_it_landed_in_the_jobs_repository(world, link, says, on_github, code):
    job = world.started()
    world.landed_says, world.on_github = says, on_github
    known = world.job(job)
    refused = refusal(world.finisher.ready_with_commit, known["lineage"], known["session"], link, "It is gone")
    assert refused.code == code
    after = world.job(job)
    assert (after["state"], after["pr"], after["proof"], world.standing(job)) == ("working", None, None, "open")


def test_a_repository_is_named_in_any_case(world):
    job = world.started()
    world.says_fixed_by(job, COMMIT.replace(SLUG, SLUG.upper()))
    assert world.job(job)["state"] == "ready"


def test_a_commit_that_left_the_default_branch_resolves_nothing(world):
    job = world.started()
    world.says_fixed_by(job, COMMIT)
    world.turn_ends(job)
    world.landed_says = "open"
    world.looks()
    assert (world.waits(job), world.standing(job), world.closed) == ("github", "fix_waits", [])


@pytest.mark.parametrize("statement", ["UPDATE fix_jobs SET proof = 'x'", "UPDATE fix_jobs SET proof = NULL"])
def test_the_file_itself_keeps_the_proof_as_it_was_said(world, statement):
    world.says_fixed_by(world.started(), COMMIT)
    with closing(sqlite3.connect(world.path)) as conn, pytest.raises(sqlite3.IntegrityError):
        conn.execute(statement)


def test_withdrawal_during_verification_survives_a_replay(world):
    job = world.started(finish=False)
    world.pull(12, "earlier-change")
    by_hand(world)
    world.says_ready(job)
    world.turn_ends(job)
    world.during = lambda _argv: world.finishes.want(job, False)
    world.looks()
    world.during = lambda _argv: None
    world.says_ready(job)
    world.looks()
    assert world.logged == [] and world.finishes.open() == []
    assert (world.standing(job), world.closed, world.merges) == ("fix_waits", [], [])


def test_an_existing_fix_cannot_resolve_a_new_report(world):
    job = world.started(finish=False)
    world.pull(12, "earlier-change")
    by_hand(world)
    world.says_ready(job)
    repeated(world, job)
    world.turn_ends(job)
    world.looks()
    assert (world.waits(job), world.standing(job), world.closed) == ("new_report", "fix_waits", [])


def test_a_merge_after_the_first_ready_is_not_an_existing_fix_on_replay(world):
    job = world.started(finish=False)
    world.pull(12, "another-branch")
    world.says_ready(job)
    by_hand(world)
    world.says_ready(job)
    world.turn_ends(job)
    world.looks()
    assert (world.standing(job), world.closed, world.merges) == ("fix_waits", [], [])


def test_what_the_operator_merged_by_hand_is_resolved_and_closed(world):
    job = world.ready()
    by_hand(world)
    world.looks()
    finished_after_a_merge_by_hand(world, job)


def test_what_was_merged_by_hand_before_ready_was_said_is_too(world):
    job = world.started()
    world.pull(12, job)
    by_hand(world)
    world.says_ready(job)
    world.turn_ends(job)
    world.looks()
    finished_after_a_merge_by_hand(world, job)


@pytest.mark.parametrize("why", ["own_checks", "refused"])
def test_what_only_the_operator_can_merge_is_sent_no_more_and_finished_once_they_did(world, why):
    job = world.ready()
    if why == "own_checks":
        files(".github/workflows/ci.yml")(world, job)
    else:
        world.merge_says = (1, "the base branch policy prohibits the merge")
    world.looks()
    world.looks(3600)
    sent = ["12"] if why == "refused" else []
    assert (world.waits(job), world.merges, world.closed) == (why, sent, [])
    by_hand(world)
    world.looks(3600)
    assert (world.standing(job), world.merges, world.closed) == ("resolved", sent, [world.job(job)["session"]])


@pytest.mark.parametrize("open_work", [True, None])
def test_what_was_merged_by_hand_with_a_warning_or_no_verdict_is_the_operators(world, open_work):
    job = world.ready()
    world.turn_ends(job, open_work=open_work)
    by_hand(world)
    world.looks()
    assert (world.standing(job), world.closed) == ("fix_waits", [])


def test_a_fork_that_was_merged_by_hand_is_not_the_jobs_own(world):
    job = world.ready()
    by_hand(world, isCrossRepository=True)
    world.looks()
    assert (world.waits(job), world.standing(job), world.closed) == ("not_own", "fix_waits", [])


def test_merged_by_hand_is_proven_before_it_is_resolved(world):
    job = world.ready()
    by_hand(world)
    world.landed_says = "open"
    world.looks()
    assert (world.waits(job), world.standing(job), world.closed) == ("merging", "fix_waits", [])
    world.landed_says = None
    world.looks(3600)
    finished_after_a_merge_by_hand(world, job)


@pytest.mark.parametrize(
    ("decision", "landed", "state", "closes"),
    [
        ("resolve", True, "free", True),
        ("resolve", False, "free", False),
        ("resolve", True, "busy", False),
        ("dismiss", True, "free", False),
    ],
)
def test_with_the_problem_resolved_by_hand_the_session_is_what_is_left(world, decision, landed, state, closes):
    job = world.ready()
    if landed:
        by_hand(world)
    world.turns(job, state)
    decides_on(decision)(world, job)
    world.looks()
    assert (world.waits(job), world.merges) == ("decided", [])
    assert world.closed == ([world.job(job)["session"]] if closes else [])
    assert world.events(job)[-1] == ("closed" if closes else "left") and world.finishes.open() == []


def test_a_merge_that_github_refuses_is_the_operators(world):
    job = world.ready()
    world.merge_says = (1, "the base branch policy prohibits the merge")
    world.looks()
    world.looks(3600)
    assert (world.waits(job), world.merges, world.standing(job)) == ("refused", ["12"], "fix_waits")
    assert "prohibits" not in " ".join(world.logged)


def test_a_merge_queue_is_waited_for_and_nothing_else_of_the_repository_merges(world):
    job = world.ready()
    world.merge_says = (0, "added to the merge queue")
    world.looks()
    assert world.waits(job) == "merging"
    other = world.started(press="press-000002", finding=_another_problem(world))
    world.pull(13, other)
    world.says_ready(other, PULL.replace("12", "13"))
    world.turn_ends(other)
    world.looks(3600)
    assert world.merges == ["12"]
    world.pulls["12"].update(state="MERGED")
    world.merge_says = None
    world.looks(3600)
    world.looks(3600)
    assert world.standing(job) == world.standing(other) == "resolved" and world.merges == ["12", "13"]


def _another_problem(world: World) -> str:
    store = FindingStore(RackDb(world.path), clock=world.clock)
    return store.capture(report("sub-another-01", description="The pond is drawn twice"), agent(lineage_of(0xB), "rs-dev-b")).id


def test_merged_but_not_on_the_default_branch_is_not_resolved(world):
    job = world.ready()
    world.landed_says = "unknown"
    world.looks()
    world.looks(3600)
    assert (world.waits(job), world.merges, world.standing(job)) == ("merging", ["12"], "fix_waits")
    world.landed_says = None
    world.looks(3600)
    finished(world, job)


def test_a_store_that_fails_is_one_line_with_no_text_in_it(world, monkeypatch):
    job = world.ready()
    monkeypatch.setattr(FixFinishes, "problem_waits", lambda *_asked: (_ for _ in ()).throw(ValueError("quagga")))
    world.looks()
    assert world.logged == [f"fixes: {job} could not be finished (ValueError)"]


# ── What moves while it is looked at ─────────────────────────────────────────────────────────────────────────────


def on_the_last_read(world: World, change: Callable[[], object]) -> None:
    """Do this once, at the last thing that is asked before the merge is sent."""
    left = [change]

    def during(argv: list[str]) -> None:
        if argv[1] == "api" and left:
            left.pop()()

    world.during = during


@pytest.mark.parametrize(
    "what",
    [
        lambda world, job: world.finishes.want(job, False),
        lambda world, _job: world.finishes.want_none(),
        lambda world, _job: setattr(world, "on", False),
        lambda world, job: world.store.stop(job),
        lambda world, job: world.turns(job, "busy"),
        lambda world, job: decides_on("defer")(world, job),
        lambda world, job: world.says_ready(job),
        lambda world, _job: world.finisher.stop(),
    ],
    ids=["taken away", "taken from all", "switched off", "stopped", "a new turn", "decided", "ready again", "the bridge stops"],
)
def test_what_changes_after_the_look_is_not_merged(world, what):
    job = world.ready()
    on_the_last_read(world, lambda: what(world, job))
    world.looks()
    assert world.merges == []


def test_switched_off_nothing_merges_and_nothing_is_asked(world):
    job = world.ready()
    world.on = False
    world.gh_calls.clear()
    world.looks(3600)
    assert (world.gh_calls, world.merges) == ([], [])
    world.on = True
    world.looks()
    finished(world, job)


def test_switched_off_between_the_mark_and_the_merge_nothing_is_sent(world, monkeypatch):
    job = world.ready()
    sending = FixFinishes.sending

    def off_after(self: FixFinishes, one: Any) -> bool:
        world.on = not sending(self, one)
        return True

    monkeypatch.setattr(FixFinishes, "sending", off_after)
    world.looks()
    assert (world.merges, world.standing(job)) == ([], "fix_waits")
    monkeypatch.undo()
    world.on = True
    world.looks()
    finished(world, job)


def test_switched_off_in_a_pass_the_next_job_is_not_looked_at(world):
    world.ready()
    other = world.started(press="press-000002", finding=_another_problem(world))
    world.pull(13, other)
    world.says_ready(other, PULL.replace("12", "13"))
    world.turn_ends(other)
    world.during = lambda argv: setattr(world, "on", False)
    world.looks()
    assert world.merges == [] and not [argv for argv in world.gh_calls if argv[1:4] == ["pr", "view", "13"]][1:]


def test_a_tmux_that_does_not_answer_leaves_the_close_for_later(world):
    job = world.ready()
    sessions = world.finisher.rack.sessions
    world.finisher.rack = replace(world.finisher.rack, sessions=lambda: None if world.standing(job) == "resolved" else sessions())
    world.looks()
    assert (world.standing(job), world.closed) == ("resolved", [])
    world.finisher.rack = replace(world.finisher.rack, sessions=sessions)
    world.looks()
    finished(world, job)


def test_switched_off_after_the_merge_was_sent_it_is_resolved_once_it_is_on(world):
    job = world.ready()
    world.during = lambda argv: setattr(world, "on", False) if argv[1:3] == ["pr", "merge"] else None
    world.dies("after the merge was sent")
    world.looks(3600)
    assert world.standing(job) == "fix_waits"
    world.on, world.during = True, lambda _argv: None
    world.looks(3600)
    finished(world, job)


# ── The problem changed meanwhile ────────────────────────────────────────────────────────────────────────────────


def repeated(world: World, job: str) -> None:
    store = FindingStore(RackDb(world.path), clock=world.clock)
    store.capture(report("sub-again-01", repeats=world.job(job)["subject"]), agent(lineage_of(0xC), "rs-dev-c"))


def grouped(world: World, job: str) -> None:
    other = _another_problem(world)
    store = FindingStore(RackDb(world.path), clock=world.clock)
    store.link(FindingLink(other, 1, "repeat", world.job(job)["subject"]))


@pytest.mark.parametrize(
    ("change", "why"),
    [(repeated, "new_report"), (grouped, "grouped"), (another_fix, "other_fix"), (decides_on("dismiss"), "decided")],
    ids=["a new report", "grouped", "another fix", "dismissed"],
)
def test_a_problem_that_changed_is_the_operators(world, change, why):
    job = world.ready()
    world.during = lambda argv: change(world, job) if argv[1:3] == ["pr", "merge"] else None
    world.looks()
    before = world.decided(job)
    assert (world.waits(job), world.merges, world.closed) == (why, ["12"], [])
    said = world.job(job)["finish"]
    assert said["merged_at"] is not None and said["resolved_at"] is None
    world.during = lambda _argv: None
    world.looks(3600)
    assert world.decided(job) == before and world.finishes.open() == [] and world.closed == []


def test_what_is_reported_after_the_first_ready_is_the_operators_also_when_it_was_said_again(world):
    job = world.ready()
    repeated(world, job)
    world.says_ready(job)
    world.turn_ends(job)
    world.looks()
    assert (world.waits(job), world.standing(job)) == ("new_report", "fix_waits")


def test_a_report_after_all_of_it_came_back(world):
    job = world.ready()
    world.looks()
    world.clock.now += 60
    repeated(world, job)
    assert world.standing(job) == "came_back"


def test_a_history_with_no_room_is_the_operators(world, monkeypatch):
    job = world.ready()

    def full(*_asked) -> None:
        raise FindingRefused("full", "no room")

    monkeypatch.setattr(FindingStore, "resolve_in", full)
    world.looks()
    assert (world.waits(job), world.standing(job)) == ("full", "fix_waits")


def test_a_problem_of_several_findings_is_resolved_whole(world):
    first = problems(world.path)[0]
    second = _another_problem(world)
    FindingStore(RackDb(world.path), clock=world.clock).link(FindingLink(second, 1, "repeat", first))
    job = world.ready(finding=first)
    world.looks()
    finished(world, job)
    assert history(world.path, second)[0]["by_itself"]["job"] == job


def test_a_session_that_works_again_is_left_open(world):
    job = world.ready()
    world.during = lambda argv: world.turns(job, "busy") if argv[1:3] == ["pr", "merge"] else None
    world.looks()
    assert world.standing(job) == "resolved" and world.closed == [] and world.finishes.open() == []


# ── What the operator asks for ───────────────────────────────────────────────────────────────────────────────────


def test_two_presses_make_one_job_and_the_second_changes_nothing(world):
    job = world.ready()
    subject = world.job(job)["subject"]
    (again,) = world.store.start("press-000009", [Asked(subject, rev(world.path, subject), BOX)], [BOX], finish=True).subjects
    assert again.outcome == "has_job"
    world.looks()
    finished(world, job)


def test_a_press_that_does_not_ask_takes_nothing_away(world):
    job = world.started()
    subject = world.job(job)["subject"]
    (again,) = world.store.start("press-000009", [Asked(subject, 1, BOX)], [BOX]).subjects
    assert again.job["finish"] is not None


def test_it_cannot_be_taken_away_while_a_merge_is_on_its_way(world):
    job = world.ready()
    world.dies("after the merge was sent")
    assert refusal(world.finishes.want, job, False).code == "merging"
    assert world.finishes.want_none() == (0, [job])
    world.looks()
    finished(world, job)
    assert refusal(world.finishes.want, job, False).code == "bad_state"
    assert world.finishes.want_none() == (0, [])


def test_a_job_that_is_over_cannot_be_asked(world):
    job = world.started(finish=False)
    world.store.stop(job)
    assert refusal(world.finishes.want, job, True).code == "bad_state"
    assert refusal(world.finishes.want, "FIX-0000ffff", True).code == "unknown_job"
    assert world.finishes.want(job, False)["finish"] is None


def test_one_that_was_stopped_after_its_merge_was_sent_is_left_to_the_operator(world):
    job = world.ready()
    world.dies("after the merge was sent")
    world.store.stop(job)
    world.looks(3600)
    assert world.finishes.open() == [] and world.standing(job) == "fix_waits" and world.closed == []


# ── The pace ─────────────────────────────────────────────────────────────────────────────────────────────────────


def test_github_is_asked_less_and_less_and_then_not_at_all(world):
    world.ready()
    world.pulls["12"]["statusCheckRollup"] = RUNNING
    views = lambda: len([argv for argv in world.gh_calls if argv[1:3] == ["pr", "view"]])  # noqa: E731
    world.gh_calls.clear()
    for _ in range(int(3600 / 15)):
        world.looks(15)
    first_hour = views()
    assert first_hour < 40
    for _ in range(int(30 * 3600 / 300)):
        world.looks(300)
    assert views() < 130
    world.gh_calls.clear()
    world.looks(24 * 3600)
    assert world.gh_calls == []
    # Another turn asks at once.
    job = world.finishes.open()[0].job["id"]
    world.pulls["12"]["statusCheckRollup"] = GREEN
    world.turn_ends(job)
    world.looks()
    finished(world, job)


def test_nothing_is_asked_while_the_bridge_itself_says_no(world):
    job = world.started()
    world.pull(12, job)
    world.says_ready(job)
    world.gh_calls.clear()
    for _ in range(20):
        world.looks(60)
    assert world.gh_calls == [] and world.waits(job) == "turn"


def test_one_that_cannot_be_read_holds_no_other_up(world, monkeypatch):
    first = world.ready()
    world.pulls["12"]["state"] = 7  # an answer that gh does not give
    second = world.started(press="press-000002", finding=_another_problem(world))
    world.pull(13, second)
    world.says_ready(second, PULL.replace("12", "13"))
    world.turn_ends(second)
    world.looks()
    assert world.merges == ["13"] and world.standing(second) == "resolved" and world.standing(first) == "fix_waits"


# ── The store ────────────────────────────────────────────────────────────────────────────────────────────────────

BEFORE = rack_db.MIGRATIONS.index(rack_db._SCHEMA_V32)


def dump(path: Path) -> dict[str, list[tuple]]:
    with sqlite3.connect(path) as conn:
        names = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        rows = {name: [tuple(row) for row in conn.execute(f'SELECT * FROM "{name}"')] for name in names}
        kept = conn.execute("SELECT type, name, sql FROM sqlite_master WHERE type IN ('index', 'trigger') ORDER BY name")
        return {**rows, "its indexes and triggers": [tuple(row) for row in kept]}


def test_the_rung_keeps_every_row_index_and_trigger(tmp_path, monkeypatch):
    path = tmp_path / "rack.sqlite"
    with monkeypatch.context() as patch:
        patch.setattr(rack_db, "MIGRATIONS", rack_db.MIGRATIONS[:BEFORE])
        patch.setattr(rack_db, "SCHEMA_VERSION", BEFORE)
        problems(path, 3)
        with sqlite3.connect(path) as conn:
            for n, state in enumerate(("queued", "ready", "stopped"), 1):
                claimed = (
                    (None, None, None, None)
                    if state == "queued"
                    else (lineage_of(n), f"wt-{n}", 5, None if state == "working" else 6)
                )
                conn.execute(
                    "INSERT INTO fix_jobs (seq, id, subject, repository, state, lineage, session, started_at, settled_at, pr, at)"
                    " VALUES (?, ?, (SELECT id FROM findings WHERE seq = ?), ?, ?, ?, ?, ?, ?, ?, 4)",
                    (n, f"FIX-{n:08d}", n, BOX, state, *claimed, PULL if state == "ready" else None),
                )
                conn.execute("INSERT INTO fix_job_moves (job, n, event, state, at) VALUES (?, 1, 'start', 'queued', 4)", (n,))
    before = dump(path)
    world = World(path)
    with monkeypatch.context() as patch:
        patch.setattr(rack_db, "MIGRATIONS", rack_db.MIGRATIONS[: BEFORE + 1])  # a later rung changes nothing here
        patch.setattr(rack_db, "SCHEMA_VERSION", BEFORE + 1)
        with RackDb(path).read() as conn:
            assert conn.execute("SELECT COUNT(*) FROM fix_finishes").fetchone()[0] == 0
        after = dump(path)
    added = {"fix_finishes", "fix_finish_moves"}
    assert set(after) - set(before) == added
    for name, rows in before.items():
        if name == "its indexes and triggers":
            assert set(rows) <= set(after[name])
        else:
            assert after[name] == rows, name
    world.bridge()
    # One from before is an ordinary job. It can be asked for, and needs a `ready` whose commit was read.
    assert world.job("FIX-00000002")["finish"] is None
    world.finishes.want("FIX-00000002", True)
    world.looks()
    assert world.finishes.open() == [] and world.merges == []


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM fix_finishes",
        "DELETE FROM fix_finish_moves",
        "UPDATE fix_finish_moves SET at = 1",
        "UPDATE fix_finishes SET merged_at = NULL",
        "UPDATE fix_finishes SET sent_head = 'x'",
        "UPDATE fix_finishes SET asked_at = 1",
        "UPDATE fix_finishes SET over_at = 1",
        "UPDATE fix_finishes SET waits = 'decided'",
        "UPDATE fix_finishes SET repairs = 3",
    ],
)
def test_the_file_itself_refuses_to_forget_how_a_job_finished(world, statement):
    world.ready()
    world.looks()
    with closing(sqlite3.connect(world.path)) as conn, pytest.raises(sqlite3.IntegrityError):
        conn.execute(statement)


def test_the_history_says_each_move(world):
    job = world.ready()
    with world.store.db.write() as conn:
        note_finish(conn, world.job(job)["seq"], "left", "decided", 9.7, waits="decided")
        rows = conn.execute("SELECT n, event, detail, at FROM fix_finish_moves ORDER BY n").fetchall()
    assert [(row["n"], row["event"], row["detail"]) for row in rows] == [
        (1, "asked", None),
        (2, "ready", ONE),
        (3, "left", "decided"),
    ]
    assert rows[-1]["at"] == 9
