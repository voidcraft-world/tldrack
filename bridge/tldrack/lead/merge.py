"""`lead merge <step>`: the bridge merges a step's pull request, after checking it itself.

Why the bridge and not the lead: lead/runs.py § THE MERGE SETTING. This module is the check, as a table run
in order like close.py's: the FIRST failing row refuses, with its code, so the lead learns exactly what is
missing. Every fact comes from the bridge's own store and from GitHub (`gh pr view`), never from what the
lead or the worker wrote.

The rows, in order:
1. the run's merge setting is `auto` (MANUAL-MERGE: the operator merges, or flips the toggle);
2. the step is a change step of this run, with its own pull request: the PR the run's task group opened for
   the step's branch, whose head branch and base branch GitHub confirms;
3. it is open, not a draft, and GitHub says it merges cleanly;
4. its head is the commit the worker reported tested with `lead ready`;
5. its checks have started, unless the repository's pull requests never get any (§ CHECKS THAT NEVER STARTED);
6. its checks pass, or it has none. A failing or a pending check refuses, and the refusal names it;
7. its worker is free or gone: a busy worker may still push.

The merge itself never takes `--admin`, never `--auto`, never bypasses a check, and passes
`--match-head-commit`, so GitHub refuses it if anything was pushed after the checks were read. It never
deletes a branch: that, and the worktree, are the harbor's CLEAN.

── THE METHOD IS THE REPOSITORY'S HABIT ──────────────────────────────────────
A merge commit, a squash or a rebase, as the repository's last merged pull requests were (`habit`): a merge
commit has two parents, a squash or rebase one. The habit must be a method the repository allows; with no
history, the first allowed of merge, squash, rebase. A lead never chooses it.

── CHECKS THAT NEVER STARTED ─────────────────────────────────────────────────
"It has no checks" passes for a repository that has no CI. On 2026-12-02 GitHub Actions was down, a PR got
ZERO checks on two pushes where every earlier PR of its repository had fifteen, and the bridge read that
as "none": `lead status` printed `CI none` and NEXT offered the merge. So an empty rollup asks one more
fact: did the repository's last `HABIT_SAMPLE` merged PRs into the same base carry a check (`gets_checks`;
the field rides on the call the habit already makes)? If any did, this PR's checks have NOT STARTED
(`CI_NOT_STARTED`), and that refuses (`checks_missing`). If none did, or there is no merged PR yet, no
checks is still a pass. If gh cannot say, it refuses (`gh_error`): never a merge on a guess.

Every reader of a worker's CI reads the same word (runs.py `ci_overlay`, laid on in service.py `_workers`):
`lead status`, NEXT and the watcher's wake. That overlay also fixes the other half of the same day: a wake
said `CI passing` while five checks on a NEWER head were still pending, because the plugin's reading was
of the PR's previous head (its `ci_head`), kept until its next read. A reading of any head but the PR's
current one, or a claim the PR does not carry yet, reads `pending`. The watcher wakes on passing or failing
and on `none` for an open PR. A lead may have read `ready` before publication, and in a repository without
checks no later result will wake it to merge or close.

── ORDER: MERGE, THEN CLOSE ──────────────────────────────────────────────────
`lead merge` runs while the worker is still alive, and `lead close` after it. Merging first means a refusal
(a check gone red, a conflict) still finds the worker in its tree to fix it; closing first would have
killed it. The close's own proof still runs whole: the merge is recorded on the step with the head GitHub
merged, and the service lays that over the plugin's record (runs.py `merged_overlay`), so `publication`
(close.py) finds the claim on the merged head even after GitHub deleted the branch. A step the lead closed
first can still be merged: NEXT offers it.

── RETRYING A TRANSIENT FAILURE ──────────────────────────────────────────────
An unattended run merges overnight, and GitHub fails in passing: `mergeable` reads UNKNOWN until GitHub has
worked it out, an API call answers a 5xx, a GraphQL call answers "Something went wrong while executing your
query", gh times out. One `lead merge` rides those out: it tries again with backoff (`BACKOFF`), never past
`MERGE_DEADLINE` and never more than `MERGE_ATTEMPTS` times, whichever comes first (the fake clock of a test
cannot stall it). `transient` is the list of failures worth waiting for; anything else stops at once, as a
refusal always did. Checks that have not started are not waited for: after a push they stay so for minutes,
past any deadline one command should hold (§ CHECKS THAT NEVER STARTED), and NEXT offers the merge again.
Every answer after a retry says what it waited out and for how long (`Retries`: `tries`, `retried`, `waited`,
and the same at the end of a refusal's `error`).

Every try starts from nothing: the lead's key and its open run, the step, the merge setting, the worker, the
PR, its head and its checks are read again and `decide_merge` runs whole, so a REKEY or an ended run, a toggle
to MANUAL-MERGE, a push, a red check or a busy worker during the wait refuses, exactly as on a first try.

Passing trouble is not only GitHub's. A worktree plugin that does not list the run's task group for a moment
would read as "no pull request" (`worktree_error` instead, retried), and a failed fetch of origin's base while
the method is worked out is retried too. The method is never chosen from a failed read: a history gh could not
list is no history, so it waits or refuses (`no_method`) rather than fall back to the first allowed method.

A failed `gh pr merge` is ambiguous: a 502 or a timeout may come back after GitHub merged. So once a merge was
sent, the next look asks GitHub first whether that PR merged, whatever the setting now says: merged at the
commit that was sent is this command's merge, recorded as one; merged at another head is a refusal; open goes
on to the checks. A read can be stale (OPEN just after a merge), so after a merge was sent EVERY refusal asks
once more before it is said: GitHub answering a second merge "already merged" is that merge, recorded. A second `gh pr merge` is sent only after GitHub said the PR is still open, and carries
`--match-head-commit`, so nothing merges twice. Spent with that question unanswered, the result says the merge
may have landed (`merge_unconfirmed`) and records nothing; `lead status` and a second `lead merge` read it.
A merge GitHub took (`gh pr merge` exited 0, or the look after a failed one said MERGED at the commit sent) is
recorded even when the read of its merge commit fails: with `commit` None. `not_merged` answers only a state
GitHub names that is not MERGED (a merge queue).

── THE WHOLE COMMAND HAS ONE END ─────────────────────────────────────────────
The lead's CLI gives up at `MERGE_CLI_TIMEOUT`, and a bridge still merging after that leaves the lead reading
"timed out" about a merge that lands anyway. So the bridge's work has a hard end, `MERGE_BUDGET` after the
command began, and three rules keep it there:
1. no new try starts past `MERGE_DEADLINE`;
2. no gh call of the merge's thread starts unless it can end by the end (`gh_fits`; service.py `_gh` answers
   `GH_NO_TIME` instead, which is no passing failure, so it stops the command with what it was doing);
3. `gh pr merge` is sent only with time left for itself and the read that records it (`merge_fits`), so a
   merge is never sent that the command could not record.
gh is the slow part, and is held to the end call by call: a try's reads may call it more often than they
look (the worker overlay, the history, the PR), and none of those can outrun the end. git runs only when the
method is first worked out (`habit`), at most `METHOD_GIT_CALLS` calls; the rest is the bridge's own store.
So `MERGE_CLI_TIMEOUT` is the end, that git, and `CLI_SLACK` for the local work and the HTTP round trip.
Two `lead merge` calls of one step never run at once (service.py `verb_merge` answers `merging`).

── THE OTHER ONE THAT MERGES ─────────────────────────────────────────────────
A fix job that the operator started to finish by itself is merged by `fixes/finish.py`, which owns when. It asks the same table
(`decide_merge`), with the same reads (`read_checked`), method (`MergedHistory`) and command (`merge_argv`). So what a
pull request must be to be merged is said here once.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from tldrack.lead.close import GIT_TIMEOUT
from tldrack.lead.runs import AUTO_MERGE

GH_TIMEOUT = 60
#: What `run_gh` answers when there is no `gh`, and when it was stopped at its timeout.
GH_MISSING = 127
GH_TIMED_OUT = "gh: TimeoutExpired"
#: A background thread has nobody to answer a prompt; a prompt there is a hang.
GH_ENV = {"GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "GIT_TERMINAL_PROMPT": "0"}
#: A supervisor's PATH may hold none of the usual places.
GH_DIRS = ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin")
PR_URL_RE = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/(\d+)")
SHA_RE = re.compile(r"[0-9a-f]{40}")
PR_FIELDS = "number,url,state,isDraft,mergeable,mergeStateStatus,headRefName,headRefOid,baseRefName,statusCheckRollup"
#: How many of the repository's last merged PRs say what its habit is.
HABIT_SAMPLE = 10
#: How long a list of merged PRs that gh could not give is not asked for again by a reader that takes a kept one.
HISTORY_RETRY_SECONDS = 60.0
#: (`gh pr merge` flag, `gh repo view` field that allows it), in the order a repository with no history uses.
METHODS = (("--merge", "mergeCommitAllowed"), ("--squash", "squashMergeAllowed"), ("--rebase", "rebaseMergeAllowed"))
#: GitHub's `mergeStateStatus` values that refuse, and why (the rest are CLEAN, HAS_HOOKS, UNSTABLE).
MERGE_STATE_REFUSALS = {
    "DIRTY": ("conflicting", "it conflicts with its base: its worker merges the base in"),
    "BEHIND": ("behind", "it is behind its base, and the base requires it up to date: its worker merges the base in"),
    "BLOCKED": ("blocked", "the base's branch protection blocks it (a required review?): the operator merges it"),
    "DRAFT": ("draft", "it is a draft"),
}
#: § RETRYING A TRANSIENT FAILURE: the waits between tries, the last repeating; the window a new try may start
#: in; the most tries. The waits before the eighth try sum to 119 s, so the two bounds agree.
BACKOFF = (2.0, 4.0, 8.0, 15.0, 30.0)
MERGE_DEADLINE = 120.0
MERGE_ATTEMPTS = 8
#: § THE WHOLE COMMAND HAS ONE END: no gh call of a merge ends past `MERGE_BUDGET`, which leaves a try begun at
#: the deadline room for its merge and the read that records it.
MERGE_BUDGET = MERGE_DEADLINE + 2 * GH_TIMEOUT
#: The git calls of working out the method (`habit`): a rev-list, and on a miss a fetch, a rev-parse and the
#: rev-list again. Each is held to close.py's `GIT_TIMEOUT`.
METHOD_GIT_CALLS = 4
CLI_SLACK = 30
#: How long `tldrack lead merge` waits for its answer: the bridge's end, the method's git, and the slack.
MERGE_CLI_TIMEOUT = MERGE_BUDGET + METHOD_GIT_CALLS * GIT_TIMEOUT + CLI_SLACK
#: What a gh call answers that was not made, because it could have ended past the merge's end.
GH_NO_TIME = "gh: not run, it could end past this merge's deadline"
#: What gh prints for a failure that is GitHub's passing trouble, not an answer about the PR.
TRANSIENT_RE = re.compile(
    r"\bHTTP 5\d\d\b"  # GitHub's 500, 502, 503, 504
    r"|Something went wrong while executing your query"  # GitHub's GraphQL internal error
    r"|\bgh: TimeoutExpired\b"  # run_gh's own timeout
    r"|Base branch was modified"  # another merge landed on the base mid-merge: mergeability is worked out again
    r"|connection reset|i/o timeout|TLS handshake timeout|unexpected EOF",
    re.IGNORECASE,
)
_FAILING = {"FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE", "ERROR", "STALE"}


@dataclass
class MergeFacts:
    mode: str
    kind: str
    #: The PR the task group recorded for the step's branch, and the branch and base the run expects.
    pr_url: str | None
    branch: str
    base: str
    #: The worker's tested commit (`lead ready`), or None with no claim.
    claim_head: str | None
    #: The worker's live state; None when it is gone.
    worker_state: str | None = None
    already_merged: bool = False
    #: `gh pr view`, summarized by `pr_facts`; None when gh could not say.
    pr: dict | None = None
    gh_error: str | None = None
    checks: dict = field(default_factory=lambda: {"failing": [], "pending": [], "passing": 0})
    #: The worktree plugin did not list the run's task group: a hiccup, not "no pull request" (§ RETRYING).
    worker_error: str | None = None
    #: Read only when the PR has no check at all: did the repository's recent merged PRs into the base carry
    #: one (`gets_checks`)? None: not read, or gh could not say, and that refuses (§ CHECKS THAT NEVER STARTED).
    repo_checks: bool | None = None


def decide_merge(f: MergeFacts) -> tuple[str | None, str]:
    """(None, "merge") to merge, else (code, why). Pure: the module's table, in order."""
    if f.mode != AUTO_MERGE:
        return (
            "manual",
            "this lead is on MANUAL-MERGE: the operator merges its PRs, or flips the toggle on your pane to AUTO-MERGE",
        )
    if f.kind != "change":
        return "not_a_change", "a report step has no pull request"
    if f.worker_error:
        return "worktree_error", f"the worktree plugin could not say what the step's worker published: {f.worker_error}"
    if f.already_merged:
        return "merged", "its PR is already merged: `tldrack lead close` it"
    if not f.pr_url:
        return "no_pr", "the step has no pull request yet"
    if PR_URL_RE.fullmatch(f.pr_url) is None:
        return "no_pr", f"{f.pr_url} is not a GitHub pull request"
    if f.pr is None:
        return "gh_error", f"gh could not read the PR: {f.gh_error or 'no answer'}"
    pr = f.pr
    if pr["head"] != f.branch or pr["base"] != f.base:
        return (
            "not_the_steps",
            f"PR {pr['number']} merges {pr['head']} into {pr['base']}, not this step's {f.branch} into {f.base}",
        )
    if pr["state"] == "MERGED":
        return "merged", "its PR is already merged: `tldrack lead close` it"
    if pr["state"] != "OPEN":
        return "closed", f"PR {pr['number']} is closed, not open"
    if pr["draft"]:
        return "draft", f"PR {pr['number']} is a draft"
    if pr["mergeable"] == "CONFLICTING":
        return "conflicting", f"PR {pr['number']} conflicts with {f.base}: its worker merges the base in"
    if pr["mergeable"] != "MERGEABLE":
        return "unknown", f"GitHub has not worked out whether PR {pr['number']} merges yet: try again in a minute"
    if pr["merge_state"] in MERGE_STATE_REFUSALS:
        code, why = MERGE_STATE_REFUSALS[pr["merge_state"]]
        return code, f"PR {pr['number']}: {why}"
    if not f.claim_head:
        return "no_claim", "the worker has not reported a tested commit (`tldrack lead ready`): only that commit merges"
    if pr["head_sha"] != f.claim_head:
        return (
            "not_the_claim",
            f"PR {pr['number']}'s head {pr['head_sha'][:12]} is not the commit the worker reported tested "
            f"({f.claim_head[:12]}): its worker reports ready again",
        )
    if not (f.checks["failing"] or f.checks["pending"] or f.checks["passing"]):
        if f.repo_checks is None:
            return "gh_error", f"gh could not say whether {f.base}'s pull requests get checks: {f.gh_error or 'no answer'}"
        if f.repo_checks:
            return "checks_missing", not_started_why(pr["number"])
    if f.checks["failing"]:
        return "checks_failing", f"failing checks on PR {pr['number']}: {', '.join(f.checks['failing'])}"
    if f.checks["pending"]:
        return "checks_pending", f"checks still running on PR {pr['number']}: {', '.join(f.checks['pending'])}"
    if f.worker_state not in (None, "free"):
        return "worker_busy", f"its worker is {f.worker_state}: it may still push. Merge once it is free"
    return None, "merge"


def transient(text: object) -> bool:
    """Is this gh failure GitHub's passing trouble, worth another try (§ RETRYING A TRANSIENT FAILURE)? Pure."""
    return isinstance(text, str) and TRANSIENT_RE.search(text) is not None


def retryable(code: str | None, why: str) -> bool:
    """Is `decide_merge`'s refusal one a moment may lift: mergeability not worked out yet, or gh failing in
    passing, the worktree plugin not listing the task group? Every other refusal is an answer about the PR, and
    stands. Pure."""
    return code in ("unknown", "worktree_error") or (code == "gh_error" and transient(why))


def retry_wait(tries: int, remaining: float) -> float | None:
    """The wait before the next try, after `tries` tries, with `remaining` seconds of `MERGE_DEADLINE` left:
    None once either bound is spent. Pure."""
    if tries >= MERGE_ATTEMPTS or remaining <= 0:
        return None
    return min(BACKOFF[min(max(tries, 1), len(BACKOFF)) - 1], remaining)


#: Short names for what `TRANSIENT_RE` found, as a refusal lists them.
_TRANSIENT_NAMES = {
    "something went wrong while executing your query": "GraphQL internal error",
    "gh: timeoutexpired": "gh timeout",
}


def gh_fits(now: float, end: float) -> bool:
    """May a gh call start now and still end by `end`? Pure."""
    return now + GH_TIMEOUT <= end


def merge_fits(now: float, end: float) -> bool:
    """Is there time for `gh pr merge` and the read that records it? Pure."""
    return now + 2 * GH_TIMEOUT <= end


def retry_reason(code: str | None, why: str, doing: str) -> str:
    """What one try that is retried ran into, in a few words: `mergeable UNKNOWN`, `HTTP 502 while merging`. Pure."""
    if code == "unknown":
        return "mergeable UNKNOWN"
    if code == "worktree_error":
        return "worktree plugin did not list the task group"
    found = TRANSIENT_RE.search(why)
    said = found.group(0) if found else why[:60]
    return f"{_TRANSIENT_NAMES.get(said.lower(), said)} while {doing}"


@dataclass
class Retries:
    """One `lead merge`'s tries, and what each retried one ran into (§ RETRYING A TRANSIENT FAILURE). Every answer
    after a retry says both, so a lead reading a refusal knows what was waited out and for how long."""

    started: float
    tries: int = 0
    said: dict[str, int] = field(default_factory=dict)

    def retried(self, reason: str) -> None:
        self.said[reason] = self.said.get(reason, 0) + 1

    def fields(self, now: float) -> dict:
        """`tries`, `retried` and `waited` for an answer; nothing when the first try answered."""
        if self.tries <= 1:
            return {}
        listed = [f"{reason} ×{n}" if n > 1 else reason for reason, n in self.said.items()]
        return {"tries": self.tries, "retried": listed, "waited": round(now - self.started)}

    def refusal(self, code: str, why: str, now: float, **more: object) -> dict:
        """A refusal's body, its `error` ending in what was retried."""
        extra = self.fields(now)
        if extra:
            why = f"{why} (after {extra['tries']} tries over {extra['waited']}s; retried: {', '.join(extra['retried'])})"
        return {"ok": False, "code": code, "error": why, **more, **extra}


def not_started_why(number: object) -> str:
    """The refusal of a PR whose checks never started (§ CHECKS THAT NEVER STARTED). Pure."""
    return (
        f"no checks have started on PR {number}, and this repository's pull requests get them: "
        "wait, or have its worker push again"
    )


def gets_checks(listed: object) -> bool | None:
    """`gh pr list --state merged --json statusCheckRollup` → did any of those PRs carry a check? None for an
    answer that is not a list (gh could not say); False for an empty one (no merged PR yet). Pure."""
    if not isinstance(listed, list):
        return None
    return any(
        isinstance(pr, dict) and isinstance(pr.get("statusCheckRollup"), list) and pr["statusCheckRollup"] for pr in listed
    )


def checks_of(rollup: object) -> dict:
    """`statusCheckRollup` → `{failing: [names], pending: [names], passing: n}`. It mixes CheckRuns (`status` +
    `conclusion`, named by `name`) and commit statuses (`state`, named by `context`). Pure."""
    out: dict = {"failing": [], "pending": [], "passing": 0}
    for check in rollup if isinstance(rollup, list) else []:
        if not isinstance(check, dict):
            continue
        name = str(check.get("name") or check.get("context") or "a check")[:80]
        if "status" not in check and "state" in check:
            state = str(check.get("state") or "").upper()
            bucket = "failing" if state in ("FAILURE", "ERROR") else "passing" if state == "SUCCESS" else "pending"
        elif str(check.get("status") or "").upper() != "COMPLETED":
            bucket = "pending"
        else:
            bucket = "failing" if str(check.get("conclusion") or "").upper() in _FAILING else "passing"
        if bucket == "passing":
            out["passing"] += 1
        else:
            out[bucket].append(name)
    return out


def pr_facts(text: str) -> dict | None:
    """`gh pr view --json PR_FIELDS` → what `decide_merge` reads, or None for anything else. Pure."""
    try:
        view = json.loads(text)
    except ValueError:
        return None
    if not isinstance(view, dict) or not isinstance(view.get("number"), int):
        return None
    head = view.get("headRefOid")
    return {
        "number": view["number"],
        "state": str(view.get("state") or "").upper(),
        "draft": view.get("isDraft") is True,
        "mergeable": str(view.get("mergeable") or "").upper(),
        "merge_state": str(view.get("mergeStateStatus") or "").upper(),
        "head": str(view.get("headRefName") or ""),
        "base": str(view.get("baseRefName") or ""),
        "head_sha": head if isinstance(head, str) and SHA_RE.fullmatch(head) else "",
        "checks": checks_of(view.get("statusCheckRollup")),
    }


def habit(allowed: Mapping[str, object], parents: list[int]) -> str | None:
    """The `gh pr merge` flag this repository merges with (§ THE METHOD IS THE REPOSITORY'S HABIT), or None when
    it allows none. `parents`: the parent count of each recent merged PR's merge commit, newest first. Pure."""
    permitted = [flag for flag, key in METHODS if allowed.get(key) is True]
    if not permitted:
        return None
    merges = sum(1 for n in parents if n >= 2)
    singles = sum(1 for n in parents if n == 1)
    if merges or singles:
        wanted = ["--merge"] if merges >= singles else ["--squash", "--rebase"]
        for flag in wanted:
            if flag in permitted:
                return flag
    return permitted[0]


#: `run_gh` as a caller holds it: one `gh` call as (exit code, stdout), or (code, the end of its error).
Gh = Callable[[list[str]], tuple[int, str]]


def read_pull(gh: Gh, slug: str, number: str) -> tuple[dict | None, str]:
    """A pull request as `pr_facts` has it, or None and why gh could not say."""
    code, out = gh(["gh", "pr", "view", number, "--repo", slug, "--json", PR_FIELDS])
    if code:
        return None, out
    return pr_facts(out), "an answer gh pr view does not give"


def merge_argv(slug: str, number: str, method: str, head: str) -> list[str]:
    """The one command that merges. Never --admin, --auto or a bypass; --match-head-commit: GitHub refuses if anything was
    pushed after the checks were read."""
    return ["gh", "pr", "merge", number, "--repo", slug, method, "--match-head-commit", head]


class MergedHistory:
    """The last `HABIT_SAMPLE` merged PRs of a repository into a base, each with its merge commit (the method's habit) and its
    check rollup (§ CHECKS THAT NEVER STARTED): ONE `gh pr list` serves both."""

    def __init__(self, gh: Gh, clock: Callable[[], float]) -> None:
        self._gh, self._clock = gh, clock
        self._kept: dict[tuple[str, str], tuple[float, list | None]] = {}
        self._errors: dict[tuple[str, str], str] = {}

    def listed(self, slug: str, base: str, *, max_age: float) -> list | None:
        """None when gh could not say. A read younger than `max_age` is reused; a failed one is retried after
        `HISTORY_RETRY_SECONDS`, so a gh outage costs the watcher one call a minute, not one a tick."""
        now = self._clock()
        kept = self._kept.get((slug, base))
        if kept is not None:
            at, listed = kept
            if now - at < (max_age if listed is not None else min(max_age, HISTORY_RETRY_SECONDS)):
                return listed
        argv = ["gh", "pr", "list", "--repo", slug, "--state", "merged", "--base", base]
        code, out = self._gh([*argv, "--limit", str(HABIT_SAMPLE), "--json", "mergeCommit,statusCheckRollup"])
        if code and out == GH_NO_TIME:  # not asked, so no answer: status, NEXT and the watcher keep what they had
            self._errors[(slug, base)] = out
            return None
        try:
            value = json.loads(out) if code == 0 else None
        except ValueError:
            value = None
        listed = value if isinstance(value, list) else None
        self._kept[(slug, base)] = (now, listed)
        if listed is None:
            self._errors[(slug, base)] = (out if code else "an answer gh pr list does not give")[:200]
        return listed

    def why(self, slug: str, base: str) -> str:
        """Why the last read of this one failed."""
        return self._errors.get((slug, base), "no answer")

    def checks(self, slug: str, base: str, *, max_age: float) -> bool | None:
        """Do the repository's recent merged PRs into `base` carry checks? None when gh cannot say."""
        return gets_checks(self.listed(slug, base, max_age=max_age))

    def method(
        self, slug: str, base: str, *, git: Gh, root: Callable[[], str], fetch: Callable[[], str | None]
    ) -> tuple[str | None, str, bool]:
        """(the `gh pr merge` flag, "", False) for the repository's habit (§ THE METHOD IS THE REPOSITORY'S HABIT), or
        (None, why, whether a later try may read it): never a method from a failed read. `root`: its checkout here. `fetch`
        fetches origin's base into it, and says why it could not."""
        code, out = self._gh(["gh", "repo", "view", slug, "--json", ",".join(key for _flag, key in METHODS)])
        allowed = _json_object(out) if code == 0 else None
        if not allowed:
            return None, f"gh could not read how {slug} merges: {out[:200]}", transient(out)
        # The read `read_checked` may just have made serves here too: one `gh pr list` per merge, not two. A failed
        # one is read again at once: only an answer says the habit.
        kept = self._kept.get((slug, base))
        fresh = HISTORY_RETRY_SECONDS if kept is not None and kept[1] is not None else 0
        listed = self.listed(slug, base, max_age=fresh)
        if listed is None:
            said = self.why(slug, base)
            return None, f"gh could not list {slug}'s merged pull requests, which say its habit: {said}", transient(said)
        oids = [
            item["mergeCommit"]["oid"]
            for item in listed
            if isinstance(item, dict)
            and isinstance(item.get("mergeCommit"), dict)
            and SHA_RE.fullmatch(str(item["mergeCommit"].get("oid") or ""))
        ]
        parents: list[int] = []
        if oids:
            argv = ["git", "-C", root(), "rev-list", "--no-walk", "--parents", *oids]
            code, out = git(argv)
            if code:  # the merge commits are on origin's base: fetch it once and ask again
                failed = fetch()
                if failed is not None:
                    return None, f"{failed}, which holds the merge commits that say {slug}'s habit", True
                code, out = git(argv)
            if code:
                return None, f"git could not read the merge commits of {slug}'s last merged pull requests", True
            parents = [len(line.split()) - 1 for line in out.splitlines() if line.strip()]
        method = habit(allowed, parents)
        if method is None:
            return None, f"{slug} allows no merge method gh can use", False
        return method, "", False


def read_checked(facts: MergeFacts, slug: str, number: str, gh: Gh, history: MergedHistory) -> MergeFacts:
    """`facts` with GitHub's own view of the pull request laid in, and of whether the repository's get checks when it has none."""
    facts.pr, error = read_pull(gh, slug, number)
    if facts.pr is None:
        facts.gh_error = error[:300]
        return facts
    facts.checks = facts.pr["checks"]
    if not (facts.checks["failing"] or facts.checks["pending"] or facts.checks["passing"]):
        # No check at all: has it none, or have they not started? (§ CHECKS THAT NEVER STARTED)
        facts.repo_checks = history.checks(slug, facts.base, max_age=0)
        if facts.repo_checks is None:
            facts.gh_error = f"gh pr list of {slug}'s merged pull requests failed: {history.why(slug, facts.base)}"
    return facts


def _json_object(text: str) -> dict:
    try:
        value = json.loads(text)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def repo_of(url: str) -> tuple[str, str] | None:
    """`(owner/name, number)` of a GitHub pull request URL, or None."""
    match = PR_URL_RE.fullmatch(url)
    return (match.group(1), match.group(2)) if match else None


def run_gh(argv: list[str], timeout: float = GH_TIMEOUT) -> tuple[int, str]:
    """One `gh` call: (exit code, stdout), or (code, the end of stderr) when it fails. Never a prompt, never a
    hang past `timeout`, never the bridge's own working directory's branches: every call names its repository."""
    found = shutil.which("gh") or next((f"{d}/gh" for d in GH_DIRS if os.access(f"{d}/gh", os.X_OK)), None)
    if found is None:
        return GH_MISSING, "the `gh` CLI was not found on this machine"
    env = {**os.environ, **GH_ENV}
    try:
        done = subprocess.run([found, *argv[1:]], capture_output=True, text=True, timeout=timeout, check=False, env=env)
    except subprocess.TimeoutExpired:
        return 1, GH_TIMED_OUT
    except OSError as err:
        return 1, f"gh: {type(err).__name__}"
    if done.returncode:
        return done.returncode, (done.stderr.strip() or done.stdout.strip() or "gh failed")[-400:]
    return 0, done.stdout.strip()
