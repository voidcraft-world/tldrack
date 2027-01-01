"""Which files a merged result changed: the `scope` of a result whose proof is a merge.

WHAT IT SAYS. `scope.revision` is the merge commit that the run stored as proof, and `scope.paths` are the files it changed
against its first parent, so what the branch brought and not what it caught up with. A squash commit has one parent, and is read
the same. A file that was deleted is there, and one that was renamed is there under both names. A rebase merge stores only its
last commit, so it says what that one changed.

A FOLDED PATH. A scope has room for MAP_SCOPE_PATHS_MAX paths. When a merge changed more, files are folded into the directory that
holds them, the deepest first and of these the fullest, until they fit. So a path here is a file, or a directory with a change
SOMEWHERE under it, and nothing tells which: it never means that all of the directory changed. Who looks a file up asks for its
directories too. No area is dropped: a merge that touched more places at the top of the repository than there is room for says
nothing.

WHAT IS NOT KNOWN IS NULL, as it was, and never an error or a weaker proof: a commit that is not in the repository or has no
parent there (a shallow clone ends so), a repository that is gone, a git that failed, took longer than GIT_TIMEOUT_SECONDS or
printed more than GIT_MAX_BYTES, and a merge that changed nothing. The next read of the run asks again. Nothing is guessed from a
brief, a title or a plan. A report, a claim and a step delivered by hand with no commit on record have no scope. A path that the
wire would refuse, or that `cleaned` would change, is left out, because with a part taken out it names another file.

WHAT IT COSTS. One git process for each read of a run, and none once the project's store has the scope of every merge of it: a
commit does not change, so what was stored of it is handed on. That also keeps a scope whose commit was pruned since. Git reads
the project's own checkout and nothing else: no network, not even for an object that a partial clone left out.

WHICH COMMIT LANDED A PULL REQUEST (`landing_commits`) is asked of the same checkout, in one more process. The head of a pull request
does not say what it changed: that is only its last commit, and when that one caught up with the base branch, what it lists is the work of
others. So its own base branch is asked, as it was last fetched and by first parents only, for the merge that has this head as its second
parent. Without one, the squash is the only commit whose title ends in the number of the pull request, and it has the time of the merge.
What was merged by rebase, was not fetched yet, or has its number on two commits has none. This gives paths, and never a proof or a date.
"""

from __future__ import annotations

import os
from collections.abc import Collection, Iterable
from dataclasses import replace
import re
from typing import Any, NamedTuple, cast

from tldrack.project_map import wire
from tldrack.project_map.run_sources import RunRead, cleaned
from tldrack.project_map.scope import Repository
from tldrack.project_map.store import MapStore
from tldrack.short_commands import read_bounded

GIT_TIMEOUT_SECONDS = 3.0
GIT_MAX_BYTES = 16 * 1024 * 1024

#: `-z` and a status before each path: no name of a file can pass for the id of the next commit. Without `--root`, a commit with no
#: parent here prints nothing.
#: `%D` names the tip of each branch, so that one read can be told apart by branch.
_LANDED = (
    *("log", "-z", "--first-parent", "--decorate=full", "--decorate-refs=refs/remotes/"),
    "--format=%H%x1f%P%x1f%ct%x1f%D%x1f%s",
)
#: GitHub stamps a squash with the time of the merge, give or take the rounding of two clocks.
SQUASH_SECONDS = 120
#: How much older than the first merge a commit of the base branch may say that it is before git stops to look.
SKEW_SECONDS = 86_400
#: What git itself allows in no branch, and what would name more than one.
_NO_BRANCH = re.compile(r"[\x00-\x20\x7f*?\[\\~^:]")
_CHANGED = ("diff-tree", "--stdin", "-r", "-z", "--name-status", "--no-renames", "--diff-merges=first-parent")


def with_merge_scopes(read: RunRead, store: MapStore, repository: Repository | None) -> RunRead:
    """`read` with the scope of each merged result (module note). `repository` is the project's."""
    commits = {record["id"]: commit for record in read.records if (commit := _merge_commit(record)) is not None}
    if not commits or repository is None:
        return read
    held = store.read_as_of(read.project).items(commits)
    scopes: dict[str, wire.Scope | None] = {}
    for ref, commit in commits.items():
        before = cast(wire.Result, held[ref])["scope"] if ref in held else None
        if before is not None and before["revision"] == commit:
            scopes[ref] = before
    asked = {ref: commit for ref, commit in commits.items() if ref not in scopes}
    if asked:
        changed = changed_paths(repository.root, set(asked.values()))
        scopes.update((ref, _scope(commit, changed.get(commit, ()))) for ref, commit in asked.items())
    records = [
        wire.check_record({**record, "scope": scopes[record["id"]]}) if scopes.get(record["id"]) is not None else record
        for record in read.records
    ]
    return replace(read, records=records)


def changed_paths(root: str, commits: Collection[str]) -> dict[str, list[str]]:
    """The paths that each of these commits changed against its first parent. One that says nothing is left out, and none is there when
    git did not come to its end."""
    asked = [commit for commit in sorted(commits) if wire.MAP_COMMIT_RE.fullmatch(commit)]
    said = _git(root, _CHANGED, "".join(f"{commit}\n" for commit in asked))
    found: dict[str, list[str]] = {}
    paths: list[str] = []
    # A name that is not UTF-8 keeps its odd bytes as half characters, which `cleaned` changes: it is folded, and never shown.
    parts = iter(said.split("\0"))
    for part in parts:
        if len(part) == 1:
            paths.append(next(parts, ""))
        elif part:  # a commit, after the line of each that git did not find, which some versions give back
            paths = found.setdefault(part.rpartition("\n")[2], [])
    return found


class Landing(NamedTuple):
    """A pull request that was merged into `base` at `at`, as the saved index has it."""

    number: int
    head: str
    base: str
    at: int


class _Commit(NamedTuple):
    parents: list[str]
    at: int
    number: int | None

    def is_squash_at(self, at: int) -> bool:
        return len(self.parents) == 1 and abs(self.at - at) <= SQUASH_SECONDS


def _line(read: dict[str, _Commit], tips: Iterable[str]) -> list[str]:
    """What was read of a branch, from its tips down by first parents."""
    seen: dict[str, None] = {}
    for tip in tips:
        while tip in read and tip not in seen:
            seen[tip] = None
            tip = read[tip].parents[0]
    return list(seen)


def landing_commits(root: str, pulls: Collection[Landing]) -> dict[int, str]:
    """The commit that landed each of these, by number (module note). One that nothing names is left out."""
    asked = [pull for pull in pulls if pull.base and not _NO_BRANCH.search(pull.base)]
    if not asked:
        return {}
    since = max(0, min(pull.at for pull in asked) - SKEW_SECONDS)
    branches = sorted({f"--glob=refs/remotes/*/{pull.base}" for pull in asked})
    read: dict[str, _Commit] = {}
    tips: dict[str, list[str]] = {}
    for line in filter(None, _git(root, (*_LANDED, f"--max-age={since}", *branches)).split("\0")):
        commit, parents, at, names, title = line.split("\x1f", 4)
        number = re.search(r"\(#([1-9][0-9]{0,9})\)$", title)
        read[commit] = _Commit(parents.split(" "), int(at), int(number[1]) if number is not None else None)
        for name in names.split(", "):
            # refs/remotes/<remote>/<branch>: the pattern above also finds a branch whose name only ends in this one
            tips.setdefault(name.removeprefix("refs/remotes/").partition("/")[2], []).append(commit)
    found = {}
    for base in {pull.base for pull in asked}:
        line_of = _line(read, tips.get(base, ()))
        merges = {head: commit for commit in line_of for head in read[commit].parents[1:]}
        numbered: dict[int | None, list[str]] = {}
        for commit in line_of:
            numbered.setdefault(read[commit].number, []).append(commit)
        for pull in asked:
            if pull.base != base:
                continue
            named = numbered.get(pull.number, [])
            if pull.head in merges:
                found[pull.number] = merges[pull.head]
            elif len(named) == 1 and read[named[0]].is_squash_at(pull.at):
                found[pull.number] = named[0]
    return found


def _git(root: str, asked: Iterable[str], given: str = "") -> str:
    """What the repository answers, and nothing when git did not come to its end."""
    # A variable such as GIT_DIR would point git at another repository than `-C` does.
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    env |= {"LC_ALL": "C", "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}
    env |= {"GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none"}  # the second is for a git that does not know the first
    said = read_bounded(
        ["git", "--no-pager", "--no-replace-objects", "-C", root, *asked],
        given=given.encode("ascii"),
        most=GIT_MAX_BYTES,
        timeout=GIT_TIMEOUT_SECONDS,
        env=env,
    )
    return (said or b"").decode("utf-8", "surrogateescape")


def fold_paths(paths: Iterable[str], most: int = wire.MAP_SCOPE_PATHS_MAX) -> list[str]:
    """`paths` in at most `most` of them (module note), or none when that cannot be."""
    kept = set(paths)
    while len(kept) > most:
        deepest = max(path.count("/") for path in kept)
        if deepest == 0:
            return []
        inside: dict[str, list[str]] = {}
        for path in kept:
            if path.count("/") == deepest:
                inside.setdefault(path.rpartition("/")[0], []).append(path)
        for directory, members in sorted(inside.items(), key=lambda each: (-len(each[1]), each[0])):
            kept.difference_update(members)
            kept.add(directory)
            if len(kept) <= most:
                break
    return sorted(kept)


def _merge_commit(record: wire.Record) -> str | None:
    """The commit that a result's proof says it was merged as."""
    proof = cast("dict[str, Any]", record).get("proof") or {}
    return proof["commit"] if proof.get("kind") == "merge" else None


def _scope(commit: str, paths: Iterable[str]) -> wire.Scope | None:
    shown = [path for path in fold_paths(paths) if _can_be_said(path)]
    return {"paths": shown, "revision": commit, "conditions": None} if shown else None


def _can_be_said(path: str) -> bool:
    if cleaned(path) != path:
        return False
    try:
        wire._path("scope.paths", path)
    except wire.MapInvalid:
        return False
    return True
