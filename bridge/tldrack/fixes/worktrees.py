"""How a fix job gets its worktree and its session: from the worktree plugin, in process, as a LEAD's worker does
(`lead/service.py` `_spawn`), on a branch of its own from the tip of its repository's base branch.

THE BRANCH IS THE JOB'S ID, and the plugin names the session after the branch, so neither says anything of the subject.

THE LINEAGE IS THE BRIDGE'S. `create_session` takes the one that the job was claimed with, so the session is known by it from
its first moment. The plugin's route takes none: a request cannot make a session that passes for a job's.

A START TAKES MINUTES. The plugin answers at once and makes the tree and the session in a thread of the bridge, so a job is
`starting` for as long as `making` says so. A bridge that is stopped takes that thread with it. What it left behind is used by
the next start: a branch that is there is checked out or entered again, never cut twice.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

from tldrack.lead.service import WORKER_PERMISSION_MODE
from tldrack.origin_tip import fetched_tip


class Start(NamedTuple):
    """The session to start for a claimed job, on this account."""

    job: str
    repository: str
    profile: str
    lineage: dict[str, object]


def session_name(job: str) -> str:
    """The plugin's name for the session of the job's branch (its `names.py` `session_name_for`)."""
    return f"wt-{job.lower()}"


@dataclass(frozen=True)
class Worktrees:
    """`plugin`: the mounted worktree plugin, or None. `git` runs an argv and says its exit code and its output."""

    plugin: Callable[[], Any]
    git: Callable[[list[str]], tuple[int, str]]

    def repositories(self) -> list[str] | None:
        """The keys of the repositories that are served, or None: there is no plugin that can start a job."""
        rows = self.served()
        return list(rows) if rows is not None else None

    def served(self) -> dict[str, dict[str, Any]] | None:
        """The plugin's row of each repository that a job can work in, by its key, or None as in `repositories`."""
        return self._rows(self.plugin())

    def start(self, start: Start) -> str | None:
        """Have the session made. None: it is under way. Else why not, as the wire's `held`: nothing was started then."""
        plugin = self.plugin()
        rows = self._rows(plugin)
        if rows is None:
            return "no_worktrees"
        row = rows.get(start.repository)
        if row is None:
            return "not_served"
        base = fetched_tip(self.git, str(Path(row["path"]).expanduser()), row["base"])
        if base is None:
            return "failed"
        body = {
            "repo": start.repository,
            "branch": start.job,
            "profile": start.profile,
            "permission_mode": WORKER_PERMISSION_MODE,
        }
        status, said = plugin.create_session({**body, "base": base}, start.lineage)[:2]
        if status == 409:  # an earlier start of this job left its branch
            status, said = plugin.create_session({**body, "existing": True}, start.lineage)[:2]
        # `created` is false of a session or a create that was there before, under a lineage that is not this one.
        return None if status < 400 and said.get("created") else "failed"

    def making(self, job: str, repository: str) -> str | None:
        """`creating` while the plugin makes a job's session, `error` when it could not, None when it knows of none."""
        plugin = self.plugin()
        said = plugin.create_status(repository, job) if hasattr(plugin, "create_status") else None
        return said if isinstance(said, str) else None

    @staticmethod
    def _rows(plugin: Any) -> dict[str, dict[str, Any]] | None:
        if not hasattr(plugin, "create_session"):
            return None
        status, said = plugin.handle_get("/repos", {})[:2]
        rows = said.get("repos") if status == 200 else None
        return {row["key"]: row for row in rows} if isinstance(rows, list) else None
