"""The verified close: what must be true before the bridge ends a worker session.

The checks are a table, run in order. The FIRST failing check refuses, with its code, so the lead learns exactly what is
missing. Nothing an agent wrote is an input: not its "done", not Laya's ✅ (that only means "claims
done"), not a PR body. Every fact comes from the bridge's own state, tmux or git.

Closing ends only the tmux session. The worktree and the branch stay for the PR, and the harbor's
CLEAN removes them once it lands; the conversation is already archived by the session ledger, so a
closed worker loses nothing.

A worker whose session is already GONE can still be closed: there is nothing to kill, so the session
checks (state, questions in its terminal, descendants) have nothing to say, while the name check,
the tree and the claim still decide. That is how a worker that crashed after its PR opened is put away.

── DELIVERED BY HAND ─────────────────────────────────────────────────────────
A change step normally closes on its CLAIM: the tested commit its worker reported with `lead ready`,
found on the pushed branch. When that door is shut (2026-11-27: every `ready` of a run was refused,
so the operator pushed each branch and the PRs were opened and merged by hand) there is no claim, and
the close used to refuse for good; the steps ended `abandoned` with their work on the base.
So a step with NO claim also closes when its own branch has a MERGED pull request and the worktree's
clean HEAD is that PR's head: nothing in the tree is newer than what merged. Both facts are the
bridge's (the group's PR index, `git rev-parse`), never the worker's word. The close record says
`delivered: "by hand"`, and `lead status` prints it, so the run's report does not read as a normal
publication. A step already `abandoned` can be closed after all once its work is on the base
(`delivered`): abandoning was the only way past a close that refused merged work, here and in § A GONE
TREE. It passes the same table as any other step.

── DELIVERED ─────────────────────────────────────────────────────────────────
A worker's work is on the base when its own PR merged OR its branch landed: the worktree plugin's rule,
and its two facts (`pr_state`, the `landing` stamp). plugins/worktree/worktree/task_groups.py § Delivered
owns why either counts. The lead read only `pr_state`, and a PR whose head moved past the worker's claim
(GitHub's "Update branch") never matches the plugin's PR index: 2026-11-28, a step whose PR had merged
still read `open`, and only its stamp said it had landed. So every reader here asks `delivered`: the
close, the dependencies of the next spawn, the `merged` wake.
Once the pushed branch is deleted, the commit that stands in for its tip is `delivered_tip`: the merged
PR's head, or the tip the stamp kept. A stamp that kept none (its branch was gone before stamps kept
one) is trusted only when it names the worker's own PR, whose head the plugin recorded.

── A GONE TREE ───────────────────────────────────────────────────────────────
The harbor's CLEAN removes a worker's tree and branch once its work lands, and the operator may remove
them sooner. The close then refused for good (`git could not read the worktree`, 2026-11-28), so a
merged step could only be abandoned. A tree that is gone holds nothing uncommitted and has no HEAD of
its own: the dirty check has nothing to say, the step's branch in the repository stands in for HEAD (a
branch that is gone too leaves nothing unpushed), and git answers from the main checkout. The claim is
judged exactly as before. Gone is git's own answer, a `git worktree list` that names no directory for
the branch, never the plugin's silence: a list nobody could read is "could not tell", and refuses.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

GIT_TIMEOUT = 20
#: The state words /snapshot serves; only `free` lets a session be closed.
CLOSABLE_STATE = "free"
SHA_RE = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


@dataclass
class CloseFacts:
    run_open: bool
    step_known: bool
    kind: str | None
    worker_session: str | None
    recorded_lineage: str | None
    run_identity: str
    #: The live session by the worker's name: its lineage id and parent id; None when no session has the name.
    live_lineage: str | None = None
    live_parent: str | None = None
    live: bool = False
    state: str | None = None
    open_questions: list[str] = field(default_factory=list)
    children_running: int = 0
    #: True clean, False dirty, None git could not tell (refuses). Not asked of a tree that is gone.
    tree_clean: bool | None = None
    #: No worktree holds the step's branch any more (§ A GONE TREE).
    tree_gone: bool = False
    claim_head: str | None = None
    #: Is the claim on the pushed branch tip (or, that branch deleted, the delivered tip)? None: could not tell.
    claim_published: bool | None = None
    #: Is the tree's HEAD (a gone tree: its branch, if any) on that tip too, so nothing is left unpushed?
    #: None: could not tell.
    head_published: bool | None = None
    report_ok: bool = False
    #: With no claim: the commit its delivery proved (`delivered_tip`), and whether the tree's HEAD (a gone
    #: tree: its branch, if any) is that commit (None: could not tell). § DELIVERED BY HAND.
    merged_head: str | None = None
    head_at_merge: bool | None = None
    #: Is the worker's work on the base (`delivered`)? Not a check: what lets an `abandoned` step be closed
    #: after all, on the same table as any other.
    on_base: bool = False


def decide_close(f: CloseFacts) -> tuple[str | None, str]:
    """(None, "closed") to close, else (code, why). Pure: the truth table, in the plan's order."""
    if not f.run_open or not f.step_known:
        return "unknown_step", "that step is not in an open run"
    if not f.worker_session:
        return "unknown_step", "that step has no worker to close"
    if f.live and (f.recorded_lineage is None or f.live_lineage != f.recorded_lineage):
        return "not_the_worker", f"the live '{f.worker_session}' is another agent wearing the name"
    if f.live and f.live_parent != f.run_identity:
        return "not_worker_of_run", f"'{f.worker_session}' was not spawned by this run's lead"
    if f.live and f.state != CLOSABLE_STATE:
        return (f.state or "unknown"), f"'{f.worker_session}' is {f.state or 'unknown'}, not free"
    if f.open_questions:
        return "open_question", f"open questions: {', '.join(f.open_questions)}"
    if f.live and f.children_running:
        return "children_running", f"{f.children_running} of its own sessions still run"
    if not f.tree_gone and f.tree_clean is None:
        return "git_error", "git could not read the worktree"
    if not f.tree_gone and not f.tree_clean:
        return "dirty", "the worktree has uncommitted changes"
    where = "branch" if f.tree_gone else "worktree"
    if f.kind == "report":
        if not f.report_ok:
            return "no_report", "no saved report (tldrack lead report <file>)"
        return None, "closed"
    if not f.claim_head and f.merged_head:
        if f.head_at_merge is None:
            return "git_error", f"could not read the {where}'s HEAD"
        if not f.head_at_merge:
            return "unmerged_commits", f"the {where}'s HEAD is not the commit its merged PR carried"
        return None, "closed"
    if not f.claim_head:
        return "no_claim", "the worker has not reported ready with a tested commit, and its branch has no merged PR"
    if f.claim_published is None or f.head_published is None:
        return "git_error", "could not read the pushed branch"
    if not f.claim_published:
        return "claim_unpublished", "the claimed commit is not on the pushed branch or PR head"
    if not f.head_published:
        return "unpublished_commits", f"the {where} has commits after the claim that are not pushed"
    return None, "closed"


def delivery(f: CloseFacts) -> str:
    """How a step that passes `decide_close` was delivered, for its close record: `report`, `ready` (the
    worker's claim) or `by hand` (§ DELIVERED BY HAND)."""
    if f.kind == "report":
        return "report"
    return "ready" if f.claim_head else BY_HAND


BY_HAND = "by hand"


def delivered(worker: Mapping) -> bool:
    """Is this task-group worker's work on the base (§ DELIVERED)?"""
    return worker.get("pr_state") == "merged" or bool(worker.get("landing"))


def delivered_tip(worker: Mapping) -> str | None:
    """The commit the worktree plugin proved on the base for this worker (§ DELIVERED), or None: not
    delivered, or delivered with no commit anybody kept."""
    stamp = worker.get("landing")
    tip = None
    if worker.get("pr_state") == "merged":
        tip = worker.get("pr_head")
    elif isinstance(stamp, Mapping):
        own_pr = stamp.get("how") == "pr" and str(stamp.get("pr")) == str(worker.get("pr_url") or "").rsplit("/", 1)[-1]
        tip = stamp.get("oid") or (worker.get("pr_head") if own_pr else None)
    return tip if isinstance(tip, str) and SHA_RE.fullmatch(tip) else None


# ── the git half, injectable ────────────────────────────────────────────────

Runner = Callable[[list[str]], tuple[int, str]]


def run_git(argv: list[str]) -> tuple[int, str]:
    try:
        done = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT,
            check=False,
            env={"GIT_TERMINAL_PROMPT": "0", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""
    return done.returncode, done.stdout.strip()


@dataclass(frozen=True)
class Tree:
    """Where git reads a worker's work: its worktree and that tree's HEAD, or, the tree `gone`, the
    repository's main checkout and the step's branch (§ A GONE TREE)."""

    path: Path
    head: str = "HEAD"
    gone: bool = False


def find_tree(listed: Path | None, root: Path | None, branch: str | None, git: Runner = run_git) -> Tree | None:
    """The tree of a step's branch: the directory the worktree plugin lists, else the one git lists, else
    gone. None when nobody could say (no main checkout to ask, or `git worktree list` failed)."""
    if listed is not None and listed.is_dir():
        return Tree(listed)
    if root is None or not branch:
        return None
    code, out = git(["git", "-C", str(root), "worktree", "list", "--porcelain"])
    if code:
        return None
    path: Path | None = None
    for line in out.splitlines():
        if line.startswith("worktree "):
            path = Path(line.removeprefix("worktree "))
        elif line == f"branch refs/heads/{branch}" and path is not None and path.is_dir():
            return Tree(path)
    return Tree(root, head=f"refs/heads/{branch}", gone=True)


def tree_clean(tree: Tree | None, git: Runner = run_git) -> bool | None:
    """`git status --porcelain`, untracked files included. A failure is None, never clean: a pr.py
    helper reads a git failure as clean, which is right for a button and wrong for a kill. A gone tree is
    not asked (None): `decide_close` reads `tree_gone` first."""
    if tree is None or tree.gone:
        return None
    code, out = git(["git", "-C", str(tree.path), "status", "--porcelain"])
    return None if code else out == ""


def tree_head(tree: Tree, git: Runner = run_git) -> tuple[bool, str | None]:
    """(could git say, the commit). A gone tree's HEAD is its branch in the repository, and (True, None)
    when that branch is gone too. `for-each-ref` because it exits 0 on a missing ref: a `rev-parse` that
    fails cannot tell a missing branch from a git that timed out."""
    if not tree.gone:
        code, head = git(["git", "-C", str(tree.path), "rev-parse", "HEAD"])
        return (False, None) if code or not head else (True, head)
    code, out = git(["git", "-C", str(tree.path), "for-each-ref", "--format=%(refname) %(objectname)", tree.head])
    if code:
        return False, None
    # A pattern also matches refs UNDER it (`<branch>/x`): only the exact name is this branch.
    return True, next((line.split()[1] for line in out.splitlines() if line.split()[:1] == [tree.head]), None)


def head_is(tree: Tree | None, commit: str, git: Runner = run_git) -> bool | None:
    """Is the tree's HEAD exactly `commit`, or (a gone tree whose branch is gone too) is there no HEAD
    left to differ? None when git could not say."""
    if tree is None:
        return None
    known, head = tree_head(tree, git)
    return None if not known else head is None or head == commit


def _ancestor(path: Path, older: str, newer: str, git: Runner) -> bool | None:
    if older == newer:
        return True  # its own ancestor, and true of a commit this repository no longer holds
    code, _ = git(["git", "-C", str(path), "merge-base", "--is-ancestor", older, newer])
    return True if code == 0 else False if code == 1 else None


def publication(
    tree: Tree | None, branch: str | None, claim: str | None, worker: Mapping, git: Runner = run_git
) -> tuple[bool | None, bool | None]:
    """(claim on the pushed tip, HEAD on the pushed tip). The tip is the remote branch as `ls-remote`
    sees it now; after a merge deleted the branch, `delivered_tip` stands in."""
    if tree is None or not branch or not claim:
        return None, None
    where = tree.path
    code, out = git(["git", "-C", str(where), "ls-remote", "origin", f"refs/heads/{branch}"])
    if code:
        return None, None
    tip = out.split()[0] if out else delivered_tip(worker)
    if not tip:
        return False, False
    if git(["git", "-C", str(where), "cat-file", "-e", f"{tip}^{{commit}}"])[0]:
        git(["git", "-C", str(where), "fetch", "--no-tags", "origin", f"refs/heads/{branch}"])
    known, head = tree_head(tree, git)
    if not known:
        return None, None
    return _ancestor(where, claim, tip, git), True if head is None else _ancestor(where, head, tip, git)
