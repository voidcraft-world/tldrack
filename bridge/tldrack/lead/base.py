"""A run's base: the branch on origin its workers branch from and its pull requests open against.

WHERE IT COMES FROM. `lead start --base`, else the plan's own `run.base` (`plan_doc.py` `run_settings`), else
`main`. A plan used to say "one branch, one merge" only in its rules, which every brief prints and nothing acts on:
a lead that did not turn that sentence into a flag started its run on `main`. The base could not change after that,
and a live worker that has worked is never killed, so the operator had to close a session by hand before the run
could start over (2026-12-30). The same holds for the worker cap, `run.parallel`.

WHEN IT MAY MOVE. `tldrack lead base <branch>`, until the run's first pull request:

- The first pull request fixes it. An open one targets the old base, and a merged one put its work there, where the
  steps after it look for it. The task group holds the pull requests, so it is what refuses, in the transaction that
  moves its own copy of the base (the worktree plugin's `task_groups.py` `rebase_group`).
- A branch already cut is kept as it is: its worker goes on and its pull request opens against the new base. So the
  new base must hold every commit the branch took from the old one (`stray`), or that pull request would carry
  commits that are not the step's. An abandoned step publishes nothing (service.py `_withdraw_from_group`), so its
  branch is not asked about.
- The branch must be on origin.
- Never while a worker is being spawned (service.py `_base_settled`): a spawn reads the base, cuts a branch from it
  and joins the group, and a move between two of those would leave that worker on neither base.

The group moves first, then the run. A bridge that stops between the two leaves a run whose merges refuse, and the
same command again completes it: a move to the base a run already has goes through both.
"""

from __future__ import annotations

import re
from collections.abc import Callable

Git = Callable[[list[str]], tuple[int, str]]
DEFAULT_BASE = "main"
_SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def is_branch_name(git: Git, value: object) -> bool:
    return (
        isinstance(value, str)
        and 1 <= len(value) <= 255
        and not value.startswith("-")
        and value not in ("HEAD", "@")
        and "\x00" not in value
        and git(["git", "check-ref-format", f"refs/heads/{value}"])[0] == 0
    )


def stray(git: Git, root: str, *, branch: str, start: str | None, old: str, tip: str) -> str | None:
    """A commit `branch` took from the base `old` that the new base, at `tip`, does not hold, or None. `start` is the
    commit it was cut from; what it merged in from `old` since is asked of git."""
    code, out = git(["git", "-C", root, "merge-base", "--all", f"refs/remotes/origin/{old}", f"refs/heads/{branch}"])
    merged_in = [line for line in out.split() if _SHA.fullmatch(line)] if code == 0 else []
    taken = dict.fromkeys([*([start] if start else []), *merged_in])
    return next((sha for sha in taken if git(["git", "-C", root, "merge-base", "--is-ancestor", sha, tip])[0]), None)
