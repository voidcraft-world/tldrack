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
publication. The same proof lets a step already `abandoned` for this reason be closed after all.

── MERGE EVIDENCE ────────────────────────────────────────────────────────────
A pushed claim says the work is published, not that it landed. On a LEAD run under AUTO-MERGE a `lead merge`
was refused (a blocked base), the lead closed the step on its green, OPEN PR anyway, the worker was killed and
the plan ticked the step done: the plan said "landed" about a PR nobody had merged. So two rules:

1. Under AUTO-MERGE a change step closes only when its own PR is VERIFIED merged (`merge_guard`): the PR the
   task group recorded for the step's branch, whose head branch, base and head commit GitHub confirms
   (`verify_merge`: the head is the commit the close verified, the claim or the by-hand head), in state
   MERGED. A merge the bridge made (`lead merge`) is that proof already, stored on the step. An open PR, a
   closed unmerged one, another branch's PR, another head, or a gh that cannot say all refuse, and the worker
   lives on to fix it. One override: `lead close --open-pr` passes the OPEN refusal alone, after GitHub
   confirmed the PR is the step's own and open (the lead needs the worker's slot while the PR waits on the
   operator). Under MANUAL-MERGE the close is as before: the operator merges later.
2. In either mode a change closed before its merge is verified again later (service.py `_settle_merges`,
   on the watcher's tick and on `lead status`). How the plan uses that proof (`merge_proof`) or a saved
   report is owned by `lead/plan_link.py` — see the note there.

The proof is the step's `merged` record, the column `lead merge` already wrote, so a merge verified at the
close or after it reads exactly like one the bridge made (runs.py `merged_overlay`). A close record from
before this rule that says `delivered: "by hand"` is proof too: its PR was seen merged at the tree's HEAD.
Every other historical close waits for verification, so a restart never ticks an unproven step.

── AN ASSUMPTION HOLDS NO STEP ───────────────────────────────────────────────
A lead asked the operator about a problem that a step had found and did not own, said what the work does meanwhile,
and named the step. The step's pull request merged, and the step stayed open for over an hour, with every step after it
waiting, until the lead took the decision back and asked it again with no step. So only a BLOCKING decision holds the
close of a step it names. One with an assumption does not: the work goes on under it, the close included, and an answer
that contradicts it reopens the step from `closed` as from any other state (runs.py `REOPENABLE`). A worker's own open
question still holds the step, blocking or not: closing ends the session that the answer is for.

── A DIRTY TREE, NAMED ───────────────────────────────────────────────────────
A worker that saved its report but left an untracked file behind read `close` on NEXT, the close was refused
`dirty` with no word of what, and the lead had nothing to tell its worker: a dead end. So the `dirty`
refusal names the files (`dirty_paths`: the first `DIRTY_SHOWN` of `git status`, untracked included, and the
counts), and NEXT reads the same text before the lead tries: `lead status` reads the worktree of each step
whose line would be `close` (runs.py `next_actions`, its `dirty` argument), and such a step reads `tell` (or
`spawn --follow-up` once its worker is gone) with "close would be refused: 1 untracked (reports/gate.md)".
Only `lead status` asks git, never the watcher's tick: a tick runs every few seconds and a status is the lead's
own question. A git failure says nothing, so the line stays `close` and the close itself reports the failure.

── A SAVED REPORT'S OWN COPY ─────────────────────────────────────────────────
A report worker that ran `lead report notes/report.md` from inside its worktree saved its report, and the file it
read stayed behind, untracked: the close was refused `dirty` for the very report it was waiting for, and the lead
could only tell the worker to delete it. So for a REPORT step an untracked file whose bytes equal the report the
bridge saved (its `report_sha256`; `report_copy`) is not dirt: `dirty_paths` leaves it out, and a tree whose only
entries are such copies is clean. Every other path still counts, a copy with one byte changed included, and a
change step gets no exemption: its tree is what its PR carries. The exemption lives in the facts the service builds
(`tree_clean`, `dirty`), never in `decide_close`, so the table stays pure; NEXT reads the same facts. The habit is
the other half: `lead report -` reads the report from stdin, and the worker's first line (lead/brief.py
`worker_prompt`) says to pipe it or keep its file outside the worktree.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from tldrack.lead.runs import AUTO_MERGE, MAX_REPORT_BYTES, kind_token

GIT_TIMEOUT = 20
#: The state words /snapshot serves; only `free` lets a session be closed.
CLOSABLE_STATE = "free"
_SHA = re.compile(r"[0-9a-f]{40}")
#: What `gh pr view --json` must say for `verify_merge` (§ MERGE EVIDENCE).
PROOF_FIELDS = "number,url,state,headRefName,headRefOid,baseRefName,mergeCommit"
#: `verify_merge`'s verdicts. Only MERGED is proof; OPEN is the one `--open-pr` passes.
MERGED, OPEN = "merged", "open"
#: A verdict that is not proof → the close's refusal code under AUTO-MERGE.
MERGE_REFUSALS = {
    OPEN: "pr_open",
    "closed": "pr_closed",
    "not_the_steps": "not_the_steps",
    "not_the_claim": "not_the_claim",
    "no_pr": "no_pr",
    "unknown": "merge_unknown",
}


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
    #: True clean, False dirty, None git could not tell (refuses).
    tree_clean: bool | None = None
    #: What a dirty tree holds, as `dirty_text` says it ("" when git could not list it). § A DIRTY TREE, NAMED.
    dirty: str = ""
    claim_head: str | None = None
    #: Is the claim on the pushed branch tip (or the merged PR's head)? None: could not tell.
    claim_published: bool | None = None
    #: Is the tree's HEAD on that tip too (nothing left unpushed)? None: could not tell.
    head_published: bool | None = None
    report_ok: bool = False
    #: A report was saved, and the bridge's copy no longer hashes to it (runs.py § A SAVED REPORT).
    report_stale: bool = False
    #: With no claim: the head of the step's own MERGED pull request, and whether the tree's HEAD is that
    #: commit (None: could not tell). § DELIVERED BY HAND.
    merged_head: str | None = None
    head_at_merge: bool | None = None
    #: § MERGE EVIDENCE: the run's merge setting, the step's own PR, `verify_merge`'s verdict (None: not asked) and its why, the
    #: proof it found, and whether the lead passed `--open-pr`.
    merge_mode: str | None = None
    pr_url: str | None = None
    merge_check: str | None = None
    merge_why: str = ""
    merge_proof: dict | None = None
    open_pr_override: bool = False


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
    if f.tree_clean is None:
        return "git_error", "git could not read the worktree"
    if not f.tree_clean:
        return "dirty", "the worktree has uncommitted changes" + (f": {f.dirty}" if f.dirty else "")
    if f.kind == "report":
        if f.report_stale:
            return "stale_report", (
                "the bridge's copy of the report is missing or is not the one recorded "
                "(its worker runs `tldrack lead report <file>` again; `spawn --follow-up` if it is gone)"
            )
        if not f.report_ok:
            return "no_report", "no saved report (tldrack lead report <file>)"
        return None, "closed"
    if not f.claim_head and f.merged_head:
        if f.head_at_merge is None:
            return "git_error", "could not read the worktree's HEAD"
        if not f.head_at_merge:
            return "unmerged_commits", "the worktree's HEAD is not the commit its merged PR carried"
        return merge_guard(f)
    if not f.claim_head:
        return "no_claim", "the worker has not reported ready with a tested commit, and its branch has no merged PR"
    if f.claim_published is None or f.head_published is None:
        return "git_error", "could not read the pushed branch"
    if not f.claim_published:
        return "claim_unpublished", "the claimed commit is not on the pushed branch or PR head"
    if not f.head_published:
        return "unpublished_commits", "the worktree has commits after the claim that are not pushed"
    return merge_guard(f)


def merge_guard(f: CloseFacts) -> tuple[str | None, str]:
    """The last row for a change step (§ MERGE EVIDENCE, rule 1). Pure."""
    if f.merge_mode != AUTO_MERGE or f.merge_check == MERGED:
        return None, "closed"
    if f.merge_check == OPEN and f.open_pr_override:
        return None, "closed"
    code = MERGE_REFUSALS.get(f.merge_check or "unknown", "merge_unknown")
    why = f.merge_why or "the bridge could not verify its pull request"
    if f.merge_check == OPEN:
        why += (
            ". AUTO-MERGE closes a change once its PR merged: `tldrack lead merge` it (a refusal names what blocks it), "
            "or, to free the worker while the PR waits on the operator, `tldrack lead close --open-pr`"
        )
    return code, f"AUTO-MERGE: {why}"


def open_pr_used(f: CloseFacts) -> bool:
    """Did this close pass on `--open-pr` alone (§ MERGE EVIDENCE)? Pure."""
    return f.merge_mode == AUTO_MERGE and f.merge_check == OPEN and f.open_pr_override


def read_pr(text: str) -> dict | None:
    """`gh pr view --json PROOF_FIELDS` → what `verify_merge` reads, or None for any other answer. Pure."""
    try:
        view = json.loads(text)
    except ValueError:
        return None
    if not isinstance(view, dict) or not isinstance(view.get("number"), int):
        return None
    head = view.get("headRefOid")
    commit = view.get("mergeCommit")
    oid = commit.get("oid") if isinstance(commit, dict) else None
    return {
        "number": view["number"],
        "url": view.get("url") if isinstance(view.get("url"), str) else None,
        "state": str(view.get("state") or "").upper(),
        "branch": str(view.get("headRefName") or ""),
        "base": str(view.get("baseRefName") or ""),
        "head": head if isinstance(head, str) and _SHA.fullmatch(head) else "",
        "commit": oid if isinstance(oid, str) and _SHA.fullmatch(oid) else None,
    }


def verify_merge(pr: Mapping | None, *, branch: str, base: str, head: str, gh_error: str = "") -> tuple[str, str]:
    """(verdict, why) for the step's own PR as GitHub reads it (§ MERGE EVIDENCE). `head` is the commit the
    close verified: the PR must have merged exactly that. Only `MERGED` is proof. Pure."""
    if pr is None:
        return "unknown", f"gh could not read its PR: {gh_error or 'no answer'}"
    number = pr["number"]
    if pr["branch"] != branch or pr["base"] != base:
        return "not_the_steps", f"PR {number} merges {pr['branch']} into {pr['base']}, not this step's {branch} into {base}"
    if pr["state"] == "OPEN":
        return OPEN, f"PR {number} is open, not merged"
    if pr["state"] == "CLOSED":
        return "closed", f"PR {number} was closed without merging"
    if pr["state"] != "MERGED":
        return "unknown", f"GitHub says PR {number} is {pr['state'] or 'in no state'}"
    if pr["head"] != head:
        return (
            "not_the_claim",
            f"PR {number} merged {pr['head'][:12] or 'an unknown head'}, not the commit this close verified ({head[:12]})",
        )
    return MERGED, f"PR {number} merged"


def merge_proof(step: Mapping) -> dict | None:
    """Only the merge of the commit a step closed on proves its delivery. A reopened step can change heads."""
    proof = recorded_merge(step)
    closed = step.get("close_facts")
    if proof and isinstance(closed, Mapping) and step.get("state", "closed") == "closed":
        head = closed.get("claim") or closed.get("merged_head")
        if head and head != proof["head"]:
            return None
    return proof


def recorded_merge(step: Mapping) -> dict | None:
    """The proof a stored change step's PR merged, or None (§ MERGE EVIDENCE, rule 2): its `merged` record, or a
    by-hand close record from before the rule. None for a report step: its saved report is what it delivers. Pure."""
    if kind_token(step.get("kind")) != "change":
        return None
    record = step.get("merged")
    if isinstance(record, Mapping) and _SHA.fullmatch(str(record.get("head") or "")):
        return {key: record.get(key) for key in ("pr", "url", "head", "commit", "at")} | {"by": record.get("by") or "lead merge"}
    closed = step.get("close_facts")
    if (
        isinstance(closed, Mapping)
        and "merge" not in closed
        and closed.get("delivered") == BY_HAND
        and _SHA.fullmatch(str(closed.get("merged_head") or ""))
    ):
        return {
            "pr": None,
            "url": closed.get("pr"),
            "head": closed["merged_head"],
            "commit": None,
            "at": closed.get("at"),
            "by": BY_HAND,
        }
    return None


def delivery(f: CloseFacts) -> str:
    """How a step that passes `decide_close` was delivered, for its close record: `report`, `ready` (the
    worker's claim) or `by hand` (§ DELIVERED BY HAND)."""
    if f.kind == "report":
        return "report"
    return "ready" if f.claim_head else BY_HAND


BY_HAND = "by hand"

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


def tree_clean(path: Path | None, git: Runner = run_git) -> bool | None:
    """`git status --porcelain`, untracked files included. A failure is None, never clean: a pr.py
    helper reads a git failure as clean, which is right for a button and wrong for a kill."""
    if path is None or not path.is_dir():
        return None
    code, out = git(["git", "-C", str(path), "--no-optional-locks", "status", "--porcelain"])
    return None if code else out == ""


#: How many paths a refusal names (§ A DIRTY TREE, NAMED); the counts cover the rest.
DIRTY_SHOWN = 3


@dataclass(frozen=True)
class Dirty:
    """What `git status` lists in a worktree: the first paths, and how many entries of each kind."""

    paths: tuple[str, ...]
    untracked: int
    changed: int
    #: Untracked files left out as copies of the step's saved report (§ A SAVED REPORT'S OWN COPY).
    copies: int = 0

    @property
    def total(self) -> int:
        return self.untracked + self.changed


def read_status(out: str, limit: int = DIRTY_SHOWN, skip_untracked: Callable[[str], bool] | None = None) -> Dirty:
    """`git status --porcelain=v2 -z` → `Dirty`. v2, because every entry opens with its kind, so `run_git`'s strip
    cannot eat the first entry's leading space as it can v1's ` M path`. A rename names its old path in the next
    field, which is skipped. An untracked path `skip_untracked` accepts is counted in `copies` and nowhere else
    (§ A SAVED REPORT'S OWN COPY). Pure but for what `skip_untracked` reads."""
    fields = out.split("\0")
    paths: list[str] = []
    untracked = changed = copies = 0
    i = 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        kind = entry[:1]
        if kind == "?":
            path = entry[2:]
            if skip_untracked is not None and skip_untracked(path):
                copies += 1
                continue
            untracked += 1
        elif kind in ("1", "2", "u"):
            changed += 1
            # 1: 8 fields before the path; 2: 9 (a score), then the old path in the next field; u: 10.
            path = entry.split(" ", {"1": 8, "2": 9, "u": 10}[kind])[-1]
            if kind == "2":
                i += 1
        else:
            continue  # `!` (ignored, never asked for), a header, an empty tail
        if len(paths) < limit:
            paths.append(path)
    return Dirty(tuple(paths), untracked, changed, copies)


def dirty_text(d: Dirty) -> str:
    """ "1 untracked (reports/gate.md)", "2 changed, 3 untracked (a.py, b.py, c.md and 2 more)". Pure."""
    counts = ", ".join(f"{n} {word}" for n, word in ((d.changed, "changed"), (d.untracked, "untracked")) if n)
    more = d.total - len(d.paths)
    named = ", ".join(d.paths) + (f" and {more} more" if more > 0 else "")
    return f"{counts} ({named})" if named else counts


def dirty_paths(
    path: Path | None, git: Runner = run_git, limit: int = DIRTY_SHOWN, report_sha256: str | None = None
) -> Dirty | None:
    """The first `limit` paths `git status` lists, untracked included, and the counts (§ A DIRTY TREE, NAMED).
    None when git could not say, never an empty answer: an empty `Dirty` is a clean tree. With a report step's
    `report_sha256`, an untracked copy of that report is left out (§ A SAVED REPORT'S OWN COPY)."""
    if path is None or not path.is_dir():
        return None
    # Every untracked file, not its new directory alone: the refusal names the file the worker left, and a report's
    # copy in a new folder is judged by its own bytes.
    code, out = git(["git", "-C", str(path), "--no-optional-locks", "status", "--porcelain=v2", "-z", "--untracked-files=all"])
    return None if code else read_status(out, limit, report_copy(path, report_sha256))


def report_copy(tree: Path, report_sha256: str | None) -> Callable[[str], bool] | None:
    """Is this untracked path (relative to `tree`) a byte-for-byte copy of the saved report? None when there is no
    saved report to compare. A link, a non-file, an oversized file or an unreadable one is never a copy
    (§ A SAVED REPORT'S OWN COPY)."""
    if not report_sha256:
        return None

    def is_copy(rel: str) -> bool:
        file = tree / rel
        try:
            if file.is_symlink() or not file.is_file() or file.stat().st_size > MAX_REPORT_BYTES:
                return False
            return hashlib.sha256(file.read_bytes()).hexdigest() == report_sha256
        except OSError:
            return False

    return is_copy


def head_is(path: Path | None, commit: str, git: Runner = run_git) -> bool | None:
    """Is the worktree's HEAD exactly `commit`? None when git could not say."""
    if path is None or not path.is_dir():
        return None
    code, head = git(["git", "-C", str(path), "rev-parse", "HEAD"])
    return None if code or not head else head == commit


def _ancestor(path: Path, older: str, newer: str, git: Runner) -> bool | None:
    code, _ = git(["git", "-C", str(path), "merge-base", "--is-ancestor", older, newer])
    return True if code == 0 else False if code == 1 else None


def publication(
    path: Path | None, branch: str | None, claim: str | None, worker: Mapping, git: Runner = run_git
) -> tuple[bool | None, bool | None]:
    """(claim on the pushed tip, HEAD on the pushed tip). The tip is the remote branch as
    `ls-remote` sees it now; after a merge deleted the branch, the merged PR's head stands in."""
    if path is None or not branch or not claim or not path.is_dir():
        return None, None
    code, out = git(["git", "-C", str(path), "ls-remote", "origin", f"refs/heads/{branch}"])
    if code:
        return None, None
    tip = out.split()[0] if out else None
    if tip is None and worker.get("pr_state") == "merged":
        tip = worker.get("pr_head")
    if not tip:
        return False, False
    if git(["git", "-C", str(path), "cat-file", "-e", f"{tip}^{{commit}}"])[0]:
        git(["git", "-C", str(path), "fetch", "--no-tags", "origin", f"refs/heads/{branch}"])
    code, head = git(["git", "-C", str(path), "rev-parse", "HEAD"])
    if code:
        return None, None
    return _ancestor(path, claim, tip, git), _ancestor(path, head, tip, git)
