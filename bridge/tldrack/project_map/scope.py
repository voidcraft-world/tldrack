"""Which repository a project is, and whether it still is that one.

A project's id is opaque: it says nothing of the repository. What binds the two is a `Repository`, four facts read together:

- `key`: what the worktree plugin calls it, a name with a hash of where it is. A LEAD run stores this one, so it is what a
  historical record is attributed by. Two clones with one name have two keys.
- `root`: its main checkout.
- `identity`: its common git directory (`checkouts.py` `repo_identity`), one for the repository and all its worktrees. A
  submodule has its own, and is never read as the repository around it.
- `mark`: which git directory that is. A path says only where something is: a repository that was deleted and another one
  cloned to the same place have one key and one identity. The inode of the directory and the time its `description` was
  written tell them apart. Git writes that file when it makes a repository, and never again.

NOTHING IS GUESSED. A path in no repository, one the plugin does not serve, two rows that fit, and a repository that is not
what it was are each refused with their reason (SCOPE_REASONS). `moved` stays refused until the operator says which repository
the project is now (`MapStore.reconcile_project`). A restored backup reads as moved too: that costs one press, and the other
error would show one project's history in another.

No process is started here: a checkout is read off git's own files (`checkouts.py`).
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from tldrack.checkouts import checkout_root, repo_identity

#: Why a path or a project is no repository that can be read. `unavailable`: no plugin says which ones are served. `taken`: it
#: is another project's.
SCOPE_REASONS = ("unavailable", "no_repository", "not_served", "ambiguous", "moved", "taken")

#: The worktree plugin's rows: each has its `key` and its `path`. None: there is no plugin to ask.
Served = Iterable[Mapping[str, Any]] | None


class ScopeRefused(Exception):
    """No repository can be told for sure. The message names no path."""

    def __init__(self, reason: str, message: str) -> None:
        if reason not in SCOPE_REASONS:
            raise ValueError(f"unknown reason {reason!r}")
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class Repository:
    """A repository that was looked at (module note)."""

    key: str
    root: str
    identity: str
    mark: str


def repository_at(path: str, served: Served) -> Repository:
    """The served repository that holds `path`: its main checkout, any worktree of it, or a directory in either."""
    if served is None:
        raise ScopeRefused("unavailable", "no worktree plugin says which repositories are served")
    real = _real(path)
    # `checkout_root` climbs past what is not there: a submodule that is gone would read as the repository around it.
    root = checkout_root(real) if os.path.isdir(real) else None
    if root is None:
        raise ScopeRefused("no_repository", "the path is no directory of a repository")
    identity = repo_identity(root)
    rows = [(str(row["key"]), _real(str(row["path"]))) for row in served]
    found = [(key, at) for key, at in rows if repo_identity(at) == identity]
    if not found:
        raise ScopeRefused("not_served", "the worktree plugin does not serve this repository")
    key, main = found[0]
    if len(found) > 1 or sum(key == other for other, _ in rows) > 1:
        raise ScopeRefused("ambiguous", "more than one served repository fits")
    return Repository(key, main, identity, _mark(identity))


def check_repository(bound: Repository, served: Served) -> None:
    """Refuse unless `bound` still is the repository it was when the operator said so."""
    try:
        now = repository_at(bound.root, served)
    except ScopeRefused as refused:
        if refused.reason != "no_repository":
            raise
        now = None
    if now != bound:
        raise ScopeRefused("moved", "the project's repository is not where it was, or is another one")


def _real(path: str) -> str:
    return os.path.realpath(os.path.expanduser(path))


def _mark(identity: str) -> str:
    try:
        inode = os.stat(identity).st_ino
    except OSError:
        raise ScopeRefused("no_repository", "the repository's git directory cannot be read") from None
    try:
        made = os.stat(os.path.join(identity, "description")).st_mtime_ns
    except OSError:
        made = 0  # a template without one: the inode alone has to do
    return f"{inode}:{made}"
