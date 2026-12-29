"""A branch as its pull request would show it, read from the local git alone: no fetch, no call to a host.

Two reviews are of a branch: a LEAD step's (lead/step_review.py) and a session's own (review_evidence.py § THE BRANCH). Where
it left its base, whether part of it landed before, and who made its commits are answered here once, for both. Every reader is
handed a `git` that takes no lock (`review_evidence.run_git`), and nothing here reads a file of the checkout.

WHERE IT BEGAN. `fork_of` finds the commit it left its base at, also after it was merged. A base branch is what `origin` says,
and a local `main` or `master` only where there is no remote one: a commit nobody pushed may be this work's own beginning.

WHO MADE A COMMIT. Its author line is the same for every session of one operator, so it proves nothing. The checkout's own
reflog does: it has an entry for each commit made in it, with the second it was made. An amend and a rebase give a commit
another id and keep its author time, so either is the proof (`made_in`). A commit with neither was made somewhere else and
came by a pull, a merge, a cherry-pick or a checkout.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import partial

GitRunner = Callable[..., "bytes | None"]

SHA_RE = re.compile(r"[0-9a-f]{40}")
REFLOG_ENTRIES = 400
#: The branches a piece of work starts from: a commit on none of them is work in progress. The local ones count only where
#: there is no remote one: a commit nobody pushed may be this work's own beginning.
BASE_REFS = (
    ("refs/remotes/origin/HEAD", "refs/remotes/origin/main", "refs/remotes/origin/master"),
    ("refs/heads/main", "refs/heads/master"),
)
_WROTE_AGAIN_RE = re.compile(r"\((?:pick|reword|edit|squash|fixup|continue)\)")
_BASE_NAMES = ("main", "master")


@dataclass(frozen=True)
class Move:
    """One entry of a reflog: when, to which commit and how many parents that has, and what git called it."""

    at: int
    sha: str
    parents: int
    subject: str

    @property
    def made(self) -> bool:
        """It made a new commit, and did not only write an older one again or move to one."""
        amended = self.subject.startswith("commit (amend)")
        return (self.subject.startswith("commit") and not amended) or "Merge made by" in self.subject


@dataclass(frozen=True)
class BranchCommit:
    sha: str
    authored: int
    merge: bool
    #: What it changed; of a merge, the files that are like none of its parents: a conflict somebody resolved.
    files: tuple[str, ...]


@dataclass(frozen=True)
class Branch:
    name: str
    #: The base's own name, as a person says it: `main`.
    base: str
    base_ref: str
    #: Its change is everything from here to the files as they are. The same as `head` when it has no commit of its own.
    fork: str
    head: str
    #: Every commit between the two, the newest first. None: git did not say.
    commits: tuple[BranchCommit, ...] | None
    #: When the branch was cut, to the second. None: its reflog does not go back that far.
    cut_at: int | None
    #: It was cut at a commit of its base, not on top of other work.
    from_base: bool
    #: Its own reflog, oldest first. It is the repository's, not one checkout's.
    moves: tuple[Move, ...]


def made_in(moves: Iterable[Move]) -> tuple[frozenset[str], frozenset[int]]:
    """Which commits those reflog entries made: their ids, and the seconds they were made in (module note)."""
    made = [move for move in moves if move.made]
    return frozenset(move.sha for move in made), frozenset(move.at for move in made)


def _words(git: GitRunner, root: str, *args: str) -> list[str]:
    return (git(root, *args) or b"").decode("ascii", "replace").split()


def _sha(git: GitRunner, root: str, *args: str) -> str | None:
    said = next(iter(_words(git, root, *args)), "")
    return said if SHA_RE.fullmatch(said) else None


def reflog(git: GitRunner, root: str, ref: str) -> list[Move]:
    """Every move of a ref that its reflog keeps, oldest first."""
    shape = "--format=%H%x1f%P%x1f%gd%x1f%gs"
    out = git(root, "log", "-g", f"-n{REFLOG_ENTRIES}", "--date=unix", shape, ref, "--")
    moves = []
    for line in (out or b"").decode("utf-8", "replace").strip().split("\n"):
        sha, parents, name, subject = (line.split("\x1f", 3) + [""] * 4)[:4]
        when = re.search(r"@\{(\d+)", name)
        if when:
            moves.append(Move(int(when.group(1)), sha, len(parents.split()), subject))
    return moves[::-1]


def fork_of(git: GitRunner, root: str, base: str, head: str, start: str | None) -> str | None:
    """The commit a delivered branch left its base at, so that only its own work is between the two: what it merged in from the
    base is not. `start`, the commit the branch was cut from, is what is left when the base cannot say."""
    ask = partial(_words, git, root)
    fork = next(iter(ask("merge-base", base, head)), None)
    if fork == head:  # it is on the base already: ask what the base was before the merge that brought it in
        merges = ask("rev-list", "--ancestry-path", "--merges", "--topo-order", "--reverse", f"{head}..{base}")
        fork = next(iter(ask("merge-base", f"{merges[0]}^1", head)), None) if merges else None
    if fork is None or fork == head:
        fork = start
    return fork if fork != head and SHA_RE.fullmatch(fork or "") else None


def whole_branch(ask: Callable[..., bytes | None], tip: str, fork: str, head: str, files: Iterable[str]) -> bool:
    """Whether `files`, all that differs between `fork` and `head`, is all a branch ever delivered to the base at `tip`. A
    branch that was merged once and went on leaves its base at a commit of its own, not on the base's first-parent line. One
    that was squashed, took the base in again and went on has a commit that touched a file which no longer differs. In both,
    what landed before is in no diff. A change the branch took back reads the same, and is a doubt too."""
    line = ask("rev-list", "--first-parent", f"{fork}..{tip}")
    touched = ask("log", "--no-merges", "--no-renames", "--format=", "--name-only", "-z", f"{fork}..{head}", "--")
    if line is None or touched is None:
        return False
    after = line.decode("ascii", "replace").split()
    left_at = ask("rev-parse", "--verify", f"{after[-1]}^1" if after else f"{tip}^{{commit}}")
    if (left_at or b"").decode("ascii", "replace").strip() != fork:
        return False
    return {os.fsdecode(path) for path in touched.split(b"\0") if path} <= set(files)


def branch_of(git: GitRunner, root: str) -> Branch | None:
    """The branch a checkout is on. None when it is on none (a detached HEAD), on a base branch, or git knows no base."""
    ref = (git(root, "symbolic-ref", "-q", "HEAD") or b"").decode("utf-8", "replace").strip()
    name = ref.removeprefix("refs/heads/")
    if name in ("", ref, *_BASE_NAMES):
        return None
    head, found = _sha(git, root, "rev-parse", "--verify", "HEAD"), _base(git, root)
    if head is None or found is None or name == found[0]:
        return None
    base, base_ref = found
    moves = reflog(git, root, ref)
    cut = moves[0] if moves and moves[0].subject.startswith("branch: Created") else None
    fork = fork_of(git, root, base_ref, head, _landed_from(git, root, head, moves))
    if fork is None:
        if git(root, "merge-base", "--is-ancestor", head, base_ref) is None:
            return None  # it shares no commit with its base
        fork = head
    from_base = cut is not None and git(root, "merge-base", "--is-ancestor", cut.sha, base_ref) is not None
    commits = commits_between(git, root, fork, head)
    return Branch(name, base, base_ref, fork, head, commits, cut.at if cut else None, from_base, tuple(moves))


def _base(git: GitRunner, root: str) -> tuple[str, str] | None:
    """The base branch: its name, and the ref that says where it is."""
    for refs in BASE_REFS:
        for ref in refs:
            if _sha(git, root, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}") is None:
                continue
            at = (git(root, "symbolic-ref", "-q", ref) or b"").decode("utf-8", "replace").strip() or ref
            return at.removeprefix("refs/heads/").removeprefix("refs/remotes/origin/"), ref
    return None


def _landed_from(git: GitRunner, root: str, head: str, moves: Sequence[Move]) -> str | None:
    """Where a branch that its base was moved forward to began: below the newest commits that were made on it. A base's own
    commits, which a branch with none of its own can be moved forward to as well, were not."""
    made = {move.sha for move in moves if move.subject.startswith("commit")}
    if any(move.sha == head and move.subject.startswith("rebase") for move in moves):  # it wrote each of them again
        made |= {move.sha for move in reflog(git, root, "HEAD") if _WROTE_AGAIN_RE.search(move.subject)}
    if head not in made:
        return None
    line = _words(git, root, "rev-list", "--first-parent", f"-n{REFLOG_ENTRIES}", head)
    return next((sha for sha in line if sha not in made), None)


def commits_between(git: GitRunner, root: str, fork: str, head: str) -> tuple[BranchCommit, ...] | None:
    """Every commit after `fork`, the newest first. None when git does not say, or says something else than this reads.

    A file's name can hold every byte but NUL, a whole line of this format too, and is never empty. So a commit begins at two
    empty fields: after a merge git writes one of its own, before the files if it has any."""
    shape = ("--format=%x00%x00%H %at %P", "--name-only", "--cc", "--no-renames", "--no-ext-diff", "--no-textconv")
    out = git(root, "log", "-z", *shape, f"{fork}..{head}", "--")
    if out is None:
        return None
    found = []
    for part in (b"\0" + out).split(b"\0\0\0")[1:]:
        said, _, names = part.removeprefix(b"\0").partition(b"\0")
        sha, when, *parents = [*said.decode("ascii", "replace").split(), "", ""]
        if not SHA_RE.fullmatch(sha) or not when.isdigit():
            return None
        names = names[1:] if names[:1] in (b"\0", b"\n") else names  # git's own, before the first name
        paths = tuple(os.fsdecode(name) for name in names.split(b"\0") if name)
        found.append(BranchCommit(sha, int(when), len([one for one in parents if one]) > 1, paths))
    return tuple(found)
