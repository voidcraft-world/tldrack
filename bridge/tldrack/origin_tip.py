"""Where a new branch starts: the newest commit of a branch of `origin`, fetched now."""

from __future__ import annotations

import re
from collections.abc import Callable

_SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


def fetched_tip(git: Callable[[list[str]], tuple[int, str]], root: str, base: str) -> str | None:
    """The commit `base` is at on `origin`, for the checkout at `root`. None: it could not be fetched, and what was there
    before is no answer. `git` runs an argv and says its exit code and its output."""
    ref = f"refs/remotes/origin/{base}"
    code, _ = git(["git", "-C", root, "fetch", "--quiet", "--no-tags", "origin", f"+refs/heads/{base}:{ref}"])
    if code:
        return None
    code, sha = git(["git", "-C", root, "rev-parse", ref])
    return sha if code == 0 and _SHA.fullmatch(sha) else None
