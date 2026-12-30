"""Finishing a fix job by itself: its pull request is merged and its problem is resolved, because the operator's START said so.

Nothing merges unless the START that made the job said so, or the operator said it later on the same page. An agent cannot ask for
it, and is told that it never merges. `finishes.py` keeps what this needs to survive a stop at any moment.

ALREADY FIXED. When GitHub shows a merged pull request at the first `ready`, START alone asks the bridge to verify it.
It can be from another branch of the repository. This path can only prove a merge, never send one or ask for a repair.
It keeps the same checks on the problem, turn, repository, base, head and landing as a merge by hand.

FIXED WITH NO PULL REQUEST. A commit that went straight to the default branch is named with `ready_with_commit`. It is stored only
once GitHub shows it there, in the job's own repository, so an agent whose fix has not landed is told at once and goes on. From
then on it is an already merged one: it resolves by the same rows, and nothing is sent. That the commit fixes this problem is
the agent's word, as it is of a pull request, so its proof is kept with the job for the operator to read.

WHAT MUST HOLD, asked at the moment it merges (`_look`). The first that does not hold is why it waits, one word of
`FIX_WAITS_ITSELF` or `FIX_WAITS_OPERATOR` (schemas/src/fixes.ts):

1. The job is `ready`, and its problem still waits with this pull request and no other.
2. The pull request is the job's own: in its repository, from the branch the bridge made for it, into the default branch. An
   agent may name an open one that somebody else owns. Only the operator may merge it.
3. Its head is the commit that was there when `tldrack fix ready` was said, which the bridge read then (`ready`).
4. THE WARNING. A turn ended after that `ready`, it was judged, and its row draws no ⚠️: neither Laya nor the operator's own
   label says that work is left. A turn that nothing judged is not one without a ⚠️. The ✅ is not asked. It means that Laya is
   sure, and most good fixes end in the band between the two marks: of the first 13 jobs that asked for this, 8 did, and each
   waited for a merge by hand. `ready` is the agent's own word that it is done, and this asks whether its last message takes that
   back. It judges what the agent said of its work and not the work, so the rows after it stand beside it.
5. Its checks pass, by the table of `lead/merge.py`, "checks that never started" included. Where pull requests get no checks
   nothing else looks at the work: `checks` tells the page, before the operator presses START.
6. It changes nothing that its checks take their verdict from (`own_checks.py`).
7. It is open, no draft, and merges cleanly. Its session is idle or gone.

What of this is a pull request's is `lead/merge.py`'s, which merges for a LEAD: the reads, the table, the method, the command.

ONE THREAD, ONE MERGE AT A TIME, on a thread of its own because `gh` is slow and a job that starts must not wait for it. Two
repositories do not merge at once either, which is more than was asked.

THE PACE. What the bridge knows by itself is asked each `TICK_SECONDS`, and GitHub only once all of that holds. While it answers
the same, the pause is a quarter of the time it has done so, from FIRST_PAUSE to LAST_PAUSE, and after GIVE_UP_AFTER it is not asked
again until something moves: another `ready`, another turn, a press, or a new bridge. So one job costs GitHub some 120 looks
at most, over one day. What cannot change by waiting (`_FINAL`) is asked once. After an answer that is the operator's to get past
(`_BY_HAND`) nothing is sent again, and GitHub is asked only whether they merged it.

A REPAIR. Failing checks, or a conflict, are the agent's to repair: one fixed line is typed to its session, which holds no word of
a check, a log or a report. FIX_REPAIRS_MAX times for one job, and then the operator's. Nothing merges after it without a new
`ready`.

AFTER THE MERGE GitHub is asked twice: is it merged at that commit, and is that on the default branch (`landed.py`'s question)?
Only then is the problem resolved, and the session closed by the rule of `close_sessions`, looked at once. The worktree and
the branch stay for CLEANUP.

MERGED BY HAND IS MERGED. The operator who merges the pull request themselves, at the commit of the last `ready`, did one step of
this and took nothing back: the rest follows as after a merge of its own. When they resolved the problem too, what is left is the
session, which is closed if the fix has landed and rows 4 and 7 hold for it. At another commit it is theirs, as is all of a problem
that they decided in another way.

LESSON JOBS NEVER MERGE HERE. With Shared memory and LEAD lessons on, a current claim in the job’s repository is applied
once GitHub proves the merge on the default branch. No tab, live session or finish request is needed. Check one per pass,
oldest due first, backing off to LAST_PAUSE while it waits. A restart picks up outstanding claims from the store.

SWITCHED OFF, nothing here runs. What was sent before that is looked at once it is on again.

TEXT STAYS ON ITS ROUTE. A log line here has the type of an error or a job's id, and what `gh` printed goes nowhere.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from tldrack.fixes.engine import session_now
from tldrack.fixes.finishes import Finish, FixFinishes, LessonClaim, Tell
from tldrack.fixes.landed import PAUSE_SECONDS, GitHub
from tldrack.fixes.own_checks import Changed, decides
from tldrack.fixes.store import FixRefused, Said, StoredJob
from tldrack.fixes.wire import FIX_REPAIRS_MAX, fix_commit, fix_is_lesson, fix_pull_request
from tldrack.lead.merge import (
    GH_TIMEOUT,
    MergedHistory,
    MergeFacts,
    decide_merge,
    merge_argv,
    read_checked,
    read_pull,
    repo_of,
    transient,
)
from tldrack.lead.runs import AUTO_MERGE
from tldrack.origin_tip import fetched_tip
from tldrack.session_engine import LiveSession, SessionEngine, Sessions

FIRST_PAUSE, LAST_PAUSE = 15.0, 15 * 60.0
GIVE_UP_AFTER = 24 * 3600.0
#: How long a repository's default branch, and whether its pull requests get checks, are kept.
KEPT_SECONDS = 600.0
#: An agent that was asked to repair and is idle for this long will not say `ready` again by itself.
REPAIR_SECONDS = 3600.0
#: How long a pull request may still read as open after its merge was sent and nobody heard an answer.
LAG_SECONDS = 60.0
#: The read of a commit at `ready`, which its agent waits for: `cli.py` waits longer than two of them.
HEAD_SECONDS = 8.0

_AGAIN = "Repair that, push, and run `tldrack fix ready` again with the same --pr. Never merge it yourself."
REPAIR_LINES = {
    "failing": f"<rack-fix/> The checks of the pull request of your fix job fail. {_AGAIN}",
    "conflict": f"<rack-fix/> The pull request of your fix job does not merge cleanly into its base branch. {_AGAIN}",
}

#: `decide_merge`'s refusals in the wire's words.
_WAITS = {
    "gh_error": "github",
    "no_pr": "not_own",
    "not_the_steps": "not_own",
    "merged": "merged",
    "closed": "closed",
    "draft": "draft",
    "conflicting": "conflict",
    "behind": "conflict",
    "unknown": "checks",
    "blocked": "blocked",
    "no_claim": "head_unknown",
    "not_the_claim": "pushed",
    "checks_missing": "never_started",
    "checks_failing": "failing",
    "checks_pending": "checks",
}
#: Only another `ready` can change this, or a press.
_FINAL = ("not_own",)
#: No merge is sent after these until another `ready`, turn or press. The operator can still merge it by hand.
_BY_HAND = ("own_checks", "refused")


class Turn(NamedTuple):
    """The latest turn of a session, from its row: when it ended, and whether the row draws the ⚠️ for it. No time: it runs, or
    nobody knows. `open_work` is None when nothing judged it."""

    ended_at: float | None
    open_work: bool | None


@dataclass(frozen=True)
class Rack:
    """What the finisher asks of the bridge.

    - `sessions`: the live sessions by the lineage each wears. None: tmux could not be read.
    - `turn`: the latest turn of the session of this name.
    - `slug`: `owner/name` on GitHub of a served repository, or None. `root`: its main checkout.
    - `landed`: whether a pull request or a commit is on its default branch, in the wire's words (`landed.py`).
    - `tell`: have a line typed into a session, as part of a transaction.
    - `close`: `FixEngine.close_sessions`.
    """

    sessions: Sessions
    turn: Callable[[str], Turn]
    gh: GitHub
    git: Callable[[list[str]], tuple[int, str]]
    slug: Callable[[str], str | None]
    root: Callable[[str], str | None]
    landed: Callable[[str], str]
    tell: Tell
    close: Callable[[list[str]], Mapping[str, Any]]
    on: Callable[[], bool] = lambda: True
    changed: Callable[[], None] = lambda: None
    log: Callable[[str], None] = lambda _line: None


@dataclass
class _Pace:
    """When GitHub is asked about a job again. `about` is what the answer was for: anything new there is asked at once."""

    about: tuple[object, ...]
    said: str
    since: float
    again_at: float


@dataclass
class FixFinisher(SessionEngine):
    NAME = "fixes, by themselves"

    finishes: FixFinishes
    rack: Rack
    _paces: dict[str, _Pace] = field(default_factory=dict, init=False, repr=False)
    _lesson_checks: dict[str, tuple[float, float]] = field(default_factory=dict, init=False, repr=False)
    _bases: dict[str, tuple[str, float]] = field(default_factory=dict, init=False, repr=False)
    _history: MergedHistory = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._history = MergedHistory(self._gh, self.monotonic)

    def _log(self, line: str) -> None:
        self.rack.log(line)

    def _gh(self, argv: list[str]) -> tuple[int, str]:
        return self.rack.gh(argv, GH_TIMEOUT)

    # ── What a request asks ──

    def ready(self, lineage: str | None, session: str, link: str) -> Said:
        """Record GitHub's view with the claim. No session-supplied field can say that a PR was already merged."""
        store = self.finishes.store
        job = store.of_session(lineage)
        pr = fix_pull_request(link)
        where = repo_of(pr) if pr is not None and not fix_is_lesson(job["subject"]) else None
        pull = None
        if where is not None:
            for _ in range(2):
                pull, error = read_pull(lambda argv: self.rack.gh(argv, HEAD_SECONDS), *where)
                if pull is not None or not transient(error):
                    break
        head = (pull["head_sha"] or None) if pull else None
        merged = pull is not None and pull["state"] == "MERGED"
        return store.ready(lineage, session, link, head, already_merged=merged)

    def ready_with_commit(self, lineage: str | None, session: str, link: str, proof: str) -> Said:
        """The problem is fixed by a commit that has no pull request. Refused, with nothing stored, unless GitHub shows that it landed."""
        store = self.finishes.store
        job, commit = store.of_session(lineage), fix_commit(link)
        if commit is not None and job["pr"] is None and not fix_is_lesson(job["subject"]):
            self._must_have_landed(job, commit)
        head = commit.rpartition("/")[2] if commit is not None else None
        return store.ready(lineage, session, link, head, already_merged=True, proof=proof)

    def _must_have_landed(self, job: StoredJob, commit: str) -> None:
        slug = self.rack.slug(job["repository"])
        if slug is None:
            raise FixRefused("not_landed", "the rack cannot tell which repository on GitHub this job works in")
        if not commit.lower().startswith(f"https://github.com/{slug.lower()}/commit/"):
            raise FixRefused("not_landed", "that commit is not in the repository of this job")
        state = self.rack.landed(commit)
        if state == "open":
            raise FixRefused("not_landed", "that commit is not on the default branch, so it fixes nothing there yet")
        if state != "landed":
            raise FixRefused(
                "not_landed", "GitHub does not say that this commit is on the default branch: run the same command again"
            )

    def checks(self, repositories: Collection[str]) -> list[dict[str, Any]]:
        """Do the pull requests of each of these repositories get checks? None: nobody can say."""
        return [{"repository": one, "checks": self._gets_checks(one)} for one in repositories]

    def _gets_checks(self, repository: str) -> bool | None:
        slug = self.rack.slug(repository)
        base = self._base(slug) if slug is not None else None
        return self._history.checks(slug, base, max_age=KEPT_SECONDS) if slug is not None and base is not None else None

    # ── A pass ──

    def advance(self) -> None:
        with self._pass:
            if not self._may():
                return
            waiting = self.finishes.open()
            claims = self.finishes.lesson_claims()
            self._open = bool(waiting or claims)  # a ready after either read wakes the thread again
            self._paces = {one.job["id"]: self._paces[one.job["id"]] for one in waiting if one.job["id"] in self._paces}
            live = self.rack.sessions() if waiting else None
            moved = False
            for one in waiting:
                if live is None or not self._may():
                    break
                moved = self._advance_one(one, live) or moved
            moved = self._check_lesson(claims) or moved
        if moved:
            self.rack.changed()

    def _check_lesson(self, claims: list[LessonClaim]) -> bool:
        now = self.monotonic()
        self._lesson_checks = {c.job: self._lesson_checks.get(c.job, (now, PAUSE_SECONDS)) for c in claims}
        if not claims or not self._may() or not self.finishes.store.lessons_on():
            return False
        claim = min(claims, key=lambda c: self._lesson_checks[c.job][0])
        due, pause = self._lesson_checks[claim.job]
        if now < due:
            return False
        self._lesson_checks[claim.job] = (now + pause, min(2 * pause, LAST_PAUSE))
        try:
            pr = repo_of(claim.link)
            slug = self.rack.slug(claim.repository)
            if not slug or not pr or slug.lower() != pr[0].lower():
                return False
            return self.rack.landed(claim.link) == "landed" and self._may() and self.finishes.apply_landed(claim)
        except Exception as err:  # noqa: BLE001 — a failed read or a full lesson must not hold other jobs
            self._log(f"fixes: {claim.job} could not be applied ({type(err).__name__})")
            return False

    def _may(self) -> bool:
        return not self._stopped.is_set() and self.rack.on()

    def _advance_one(self, one: Finish, live: Mapping[str, LiveSession]) -> bool:
        """Take one job as far as it goes now. Whether anything of it changed."""
        try:
            if one.merged_at is not None:
                return self._after(one)
            if one.flight is not None:
                return self._landing(one, live)
            return self._look(one, live)
        except Exception as err:  # noqa: BLE001 — one job that cannot be read must not hold the ones behind it
            self._log(f"fixes: {one.job['id']} could not be finished ({type(err).__name__})")
            return False

    def _look(self, one: Finish, live: Mapping[str, LiveSession]) -> bool:
        """Ask everything that must hold, and merge once it does."""
        moved_on = self.finishes.problem_waits(one)
        if moved_on is not None:
            left = self.finishes.wait(one, moved_on, over=True)
            if left and moved_on == "decided":
                self._close_resolved(one, live)
            return left
        session, turn = self._session_of(one, live)
        why = self._session_waits(one, session, turn)
        if why is not None:
            return self.finishes.wait(one, why)
        about = (one.ready_at, turn.ended_at, (one.job["finish"] or {}).get("asked_at"))
        if not self._due(one, about):
            return False
        try:
            return self._ask_github(one, session, about)
        except (ValueError, KeyError, TypeError, AttributeError):  # an answer that `gh` does not give
            return self._said(one, about, "github")

    def _close_resolved(self, one: Finish, live: Mapping[str, LiveSession]) -> None:
        """The operator resolved the problem themselves. With its fix landed, the session is all that is left of the job."""
        if not self.finishes.resolved(one) or self._session_waits(one, *self._session_of(one, live)) is not None:
            return
        if self.rack.landed(one.job["pr"] or "") == "landed":
            self.rack.close([one.job["id"]])
            self.finishes.closed(one)

    def _session_of(self, one: Finish, live: Mapping[str, LiveSession]) -> tuple[LiveSession | None, Turn]:
        """The job's session, or None once it is gone, and its latest turn."""
        session = live.get(one.job["lineage"] or "")
        return session, self.rack.turn(session.name if session is not None else one.job["session"] or "")

    def _session_waits(self, one: Finish, session: LiveSession | None, turn: Turn) -> str | None:
        """Why a job waits by what the bridge knows without GitHub, or None."""
        if one.head is None:
            return "head_unknown"
        now = session_now(session)
        if now == "asks":
            return "asks"
        if one.repaired_at is not None and one.repaired_at > one.ready_at:  # nothing merges before `ready` is said again
            if now == "gone":
                return one.repair
            idle_for = self.finishes.store.clock() - one.repaired_at
            ended = turn.ended_at is not None and turn.ended_at > one.repaired_at
            return "not_ready_again" if now == "idle" and (ended or idle_for > REPAIR_SECONDS) else "repairing"
        if now == "busy":
            return "turn"
        if turn.open_work is None or turn.ended_at is None or turn.ended_at < one.ready_at:
            return "no_checkmark"
        return "flagged" if turn.open_work else None

    def _ask_github(self, one: Finish, session: LiveSession | None, about: tuple[object, ...]) -> bool:
        if one.job["proof"] is not None:  # a commit, which `ready_with_commit` saw in the job's own repository
            return self._prove(one, about, unproven="github")
        where, slug = repo_of(one.job["pr"] or ""), self.rack.slug(one.job["repository"])
        if slug is None or where is None:
            return self._said(one, about, "github")
        if where[0].lower() != slug.lower():
            return self._said(one, about, "not_own")
        slug, number = where
        base = self._base(slug)
        if base is None:
            return self._said(one, about, "github")
        if one.already_merged:
            pull, _error = read_pull(self._gh, slug, number)
            if pull is None or pull["state"] != "MERGED":
                return self._said(one, about, "github")
            if pull["base"] != base or pull["head_sha"] != one.head:
                return self._said(one, about, "not_own")
            return self._by_hand(one, about, slug, number)
        asked = MergeFacts(AUTO_MERGE, "change", one.job["pr"], branch=one.job["id"], base=base, claim_head=one.head)
        facts = read_checked(asked, slug, number, self._gh, self._history)
        refused, _why = decide_merge(facts)
        merged_head = (facts.pr or {}).get("head_sha") if refused == "merged" else None
        if merged_head is not None and merged_head == one.sent_head:
            return self._prove(one, about)  # the merge that was sent landed after a read that said it had not
        if merged_head is not None and merged_head == one.head:  # by hand
            return self._by_hand(one, about, slug, number)
        if refused == "blocked" and (facts.checks["failing"] or facts.checks["pending"]):
            refused = "checks_failing" if facts.checks["failing"] else "checks_pending"  # a required check is what blocks it
        if refused is not None:
            return self._refused(one, session, about, _WAITS.get(refused, "github"))
        pace = self._paces.get(one.job["id"])
        if pace is not None and pace.about == about and pace.said in _BY_HAND:
            return self._said(one, about, pace.said)  # it is still there to be merged by hand
        root = self.rack.root(one.job["repository"])
        why = self._own(one, slug, number, base, root) if root is not None else "github"
        if why is not None or root is None:
            return self._said(one, about, why or "github")

        def fetch() -> str | None:
            return None if fetched_tip(self.rack.git, root, base) is not None else "origin's base could not be fetched"

        method, _error, _later = self._history.method(slug, base, git=self.rack.git, root=lambda: root, fetch=fetch)
        if method is None:
            return self._said(one, about, "github")
        return self._merge(one, about, merge_argv(slug, number, method, one.head or ""))

    def _by_hand(self, one: Finish, about: tuple[object, ...], slug: str, number: str) -> bool:
        said = self._about(slug, number, one.head)
        why = "github" if said is None else "not_own" if said["isCrossRepository"] is not False else None
        return self._prove(one, about) if why is None else self._said(one, about, why)

    def _refused(self, one: Finish, session: LiveSession | None, about: tuple[object, ...], why: str) -> bool:
        if why == "merged":
            return self.finishes.wait(one, why, over=True)
        if why not in REPAIR_LINES or session is None or session.ended:
            return self._said(one, about, why)
        if one.repairs >= FIX_REPAIRS_MAX:
            return self._said(one, about, "gave_up")
        return self.finishes.ask_repair(one, why, self.rack.tell, session.name, REPAIR_LINES[why])

    def _own(self, one: Finish, slug: str, number: str, base: str, root: str) -> str | None:
        """None: it comes from the job's own repository and changes nothing that decides whether it may merge. Else why not."""
        said = self._about(slug, number, one.head)
        if said is None:
            return "github"
        if said["isCrossRepository"] is not False:
            return "not_own"  # a fork can have a branch of the same name
        path = f"repos/{slug}/pulls/{number}/files?per_page=100"
        listed = ".[] | [.status, .filename, .previous_filename] | @json"
        code, out = self._gh(["gh", "api", "--hostname", "github.com", "--method", "GET", "--paginate", path, "--jq", listed])
        changed = [Changed(*json.loads(line)) for line in out.splitlines()] if code == 0 else []
        if code or len(changed) != said["changedFiles"]:  # GitHub lists 3,000 files at most
            return "github"
        workflows = self._workflows(root, base)
        if workflows is None:
            return "github"
        return "own_checks" if decides(changed, workflows) else None

    def _about(self, slug: str, number: str, head: str | None) -> dict[str, Any] | None:
        """Where a pull request comes from and how many files it changes. None: GitHub does not say, or says it of another commit."""
        code, out = self._gh(["gh", "pr", "view", number, "--repo", slug, "--json", "isCrossRepository,changedFiles,headRefOid"])
        said = json.loads(out) if code == 0 else None
        return said if said is not None and said["headRefOid"] == head else None

    def _workflows(self, root: str, base: str) -> str | None:
        """The CI's own files as they are on the default branch now, or None when git cannot say."""
        tip = fetched_tip(self.rack.git, root, base)
        code, listed = (
            self.rack.git(["git", "-C", root, "ls-tree", "-r", "--name-only", tip, "--", ".github"]) if tip else (1, "")
        )
        if code or not listed or tip is None:
            return None if code else ""
        code, text = self.rack.git(["git", "-C", root, "grep", "-h", "-I", "-e", "", tip, "--", ".github"])
        return None if code else text

    # ── The merge ──

    def _merge(self, one: Finish, about: tuple[object, ...], argv: list[str]) -> bool:
        """Look once more at what can move meanwhile, mark the merge, and send it."""
        live = self.rack.sessions()
        if live is None or not self._may():
            return False
        session, turn = self._session_of(one, live)
        why = self._session_waits(one, session, turn)
        if why is not None:
            return self.finishes.wait(one, why)
        if not self.finishes.sending(one):
            return False
        if not self._may():  # switched off between the look and the mark
            self.finishes.not_merged(one)
            return True
        code, out = self._gh(argv)
        if code == 0:
            self.finishes.taken(one)
        return self._came_of(one, about, taken=code == 0, unsure=code != 0 and transient(out))

    def _came_of(self, one: Finish, about: tuple[object, ...], *, taken: bool, unsure: bool) -> bool:
        """What GitHub says of a merge right after it was sent. It is asked whatever `gh` said: a failure can come back after it
        landed (lead/merge.py § RETRYING A TRANSIENT FAILURE)."""
        pull, _error = read_pull(self._gh, *(repo_of(one.job["pr"] or "") or ("", "")))
        if pull is not None and pull["state"] == "MERGED" and pull["head_sha"] == one.head:
            return self._prove(one, ("flight", one.head))
        if pull is None or taken or unsure:
            return True  # nobody can say yet: `_landing` asks first, before anything is sent again
        self.finishes.not_merged(one)
        self._said(one, about, "refused" if pull["head_sha"] == one.head else "pushed")
        return True

    def _landing(self, one: Finish, live: Mapping[str, LiveSession]) -> bool:
        """A merge was sent, by this bridge or by one that was stopped, and nobody knows what came of it."""
        about = ("flight", one.sent_head)
        if not self._due(one, about):
            return False
        pull, _error = read_pull(self._gh, *(repo_of(one.job["pr"] or "") or ("", "")))
        if pull is None:
            return self._said(one, about, "merging")
        if pull["state"] == "MERGED":
            if pull["head_sha"] == one.sent_head:
                return self._prove(one, about)
            self.finishes.not_merged(one)
            return self.finishes.wait(one, "merged", over=True)
        if pull["state"] == "OPEN" and pull["head_sha"] == one.sent_head:
            pace = self._paces.get(one.job["id"])
            since = pace.since if pace is not None and pace.about == about else self.monotonic()
            # A merge queue, or a read that lags. One that `gh` never said it took is not waited for longer than that.
            if one.flight == "taken" or self.monotonic() - since < LAG_SECONDS:
                return self._said(one, about, "merging")
        self.finishes.not_merged(one)
        self._look(one._replace(flight=None), live)
        return True

    def _prove(self, one: Finish, about: tuple[object, ...], *, unproven: str = "merging") -> bool:
        """It is merged at the commit that was sent, or by hand at that of the last `ready`. On the default branch too?"""
        if self.rack.landed(one.job["pr"] or "") != "landed":
            return self._said(one, about, unproven)
        return self.finishes.merged(one) and self._after(one)

    def _after(self, one: Finish) -> bool:
        """The merge is proven: resolve the problem, then close the session. Both can be all that a stopped bridge left."""
        if not self.finishes.settle(one):
            return True
        if self.rack.sessions() is None:
            return True
        self.rack.close([one.job["id"]])
        self.finishes.closed(one)
        return True

    # ── The pace ──

    def _due(self, one: Finish, about: tuple[object, ...]) -> bool:
        pace = self._paces.get(one.job["id"])
        return pace is None or pace.about != about or self.monotonic() >= pace.again_at

    def _said(self, one: Finish, about: tuple[object, ...], why: str) -> bool:
        """Say why it waits by what GitHub answered, and when it is asked again."""
        now, before = self.monotonic(), self._paces.get(one.job["id"])
        since = before.since if before is not None and (before.about, before.said) == (about, why) else now
        pause = min(max((now - since) / 4, FIRST_PAUSE), LAST_PAUSE)
        never = why in _FINAL or now - since >= GIVE_UP_AFTER
        self._paces[one.job["id"]] = _Pace(about, why, since, float("inf") if never else now + pause)
        return self.finishes.wait(one, why)

    def _base(self, slug: str) -> str | None:
        """The default branch of a repository on GitHub, or None when nobody can say."""
        kept = self._bases.get(slug)
        if kept is not None and self.monotonic() - kept[1] < KEPT_SECONDS:
            return kept[0]
        code, out = self._gh(["gh", "repo", "view", slug, "--json", "defaultBranchRef"])
        name = ((json.loads(out) if code == 0 else {}).get("defaultBranchRef") or {}).get("name")
        if not isinstance(name, str) or not name:
            return None
        self._bases[slug] = (name, self.monotonic())
        return name
