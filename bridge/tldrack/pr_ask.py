"""Work that ends with no pull request: ask the agent, once, as its turn ends.

THE PROBLEM. An agent works in a worktree, says it is done, and stops: commits on a branch nobody
pushed. The operator finds out by reading every row, and with ten worktrees that reading is a job of
its own. The rack's PR button can make the PR, but it commits with the branch's name as the message
and `--fill` as the body, because it knows nothing about the diff. The agent that wrote it does.

THE MOMENT IS THE STOP. A guide that says "open a PR when you are done" is read before the work and
forgotten by the end of it. Claude's `Stop` hook may answer `decision: block` with a reason: the turn
goes on, and the reason is the next thing the agent reads (measured on Claude Code 2.1.355, over the
`http` relay). So the bridge asks right then. The row stays busy, since the turn did not end: no reply
to read, no ping and no Laya verdict for a turn that is still going. An agent that ignores the answer
leaves a busy row the state arbiter settles from Claude's own index, as after any missed hook.

Codex's `Stop` relay cannot answer (`profiles.py` `CODEX_REPLY_EVENTS`), and widening it would make
every Codex account trust its hooks again. A Codex session hears `HINT` beside its prompt instead.

── WHEN IT ASKS ──────────────────────────────────────────────────────────────
All of these, and only while the operator has the switch on (`features.py` `auto_pr`; off by default,
because the answer to it is a push to GitHub):

- a main-thread turn of a plain session. A LEAD's workers end in PRs through their own close
  (`lead/close.py`), and a lead edits nothing. A playbook step ends as its brief says, and a later step may be the
  one that pushes. Its session is known by its tmux stamp (`session_lineage.py`), not by what the engine holds: the
  last step's `done` closes the run before its agent's turn ends. tmux that cannot be read puts the ask off;
- it ended: nothing it started is still running, it is not a continuation a Stop hook asked for, and it
  is not in plan mode;
- its last message is not a question. An agent waiting for an answer has not finished;
- it works in a worktree the worktree plugin serves (`pull_request_view`), whose branch holds commits
  that did not land or files not committed, with no open PR;
- it was not asked about this branch before in this conversation.

── ONCE ──────────────────────────────────────────────────────────────────────
Per conversation, branch and the PR the branch last had. The answer may well be "not finished", and an
agent asked at every turn of a long task would spend a reply each time to say so again. `ASK` therefore
states the rule for the turns to come, and it stays in the conversation. A new conversation or a
compaction, which drops it, clears the record. So does a merge: work after it wants a new PR, and the
key has changed.

A PR the agent made itself is known here before GitHub's list says so (the plugin reads that once a
minute at most): `note_tool` sees the command, and the Stop after it counts as asked.

Whatever still slips through is what the rack's NEEDS PR filter lists.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable, Mapping

from voidcraft_world_bridge.shape import typed

#: A relay installed before 2026-12-28 waits 2 s (`profiles.py` `HTTP_RELAY_TIMEOUT_SECONDS`), as Codex's does. An answer built later than this may reach nobody,
#: and the row would read busy for a turn that ended: say nothing instead.
ANSWER_BUDGET_SECONDS = 1.2

#: A branch name is written into the agent's context: hold it to what a name needs, else it is "this branch".
BRANCH_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/+-]{0,119}")

#: The ways an agent opens a PR itself: the CLI in any shell command, and a GitHub MCP server's tool.
GH_PR_CREATE = re.compile(r"\bgh\s+(?:-\S+\s+\S+\s+)*pr\s+create\b")
MCP_PR_CREATE = "create_pull_request"

ASK = (
    "{branch} holds work with no pull request ({work}). If the task is finished, open it now: commit what belongs to "
    "it, take the steps this repository asks for before a pull request, push, and run `gh pr create` with a title and "
    "a body that say what changed and how you checked it. Then close with your summary and the link. Do not open one "
    "if the work is unfinished, if you need the user first, or if they or this repository said not to: say which in one "
    "line. You are asked once. In a later turn, open it as soon as the work is finished."
)

HINT = (
    "You work on {branch}, in its own worktree. When the task is finished and checked, commit, push and open its pull "
    "request with `gh pr create` before you close, unless the user or this repository said not to."
)


def turn_ended(payload: Mapping, state: str) -> bool:
    """Is this `Stop` the end of a turn that may owe a PR (module note § WHEN IT ASKS)? Pure."""
    if state != "free" or payload.get("stop_hook_active") is True or payload.get("permission_mode") == "plan":
        return False
    lines = typed(payload.get("last_assistant_message"), str, "").split("\n")
    last = next((line.strip() for line in reversed(lines) if line.strip()), "")
    return not last.rstrip("*_`) ").endswith("?")


def opens_pr(payload: Mapping) -> bool:
    """Is this tool call the agent opening a pull request itself? Pure."""
    tool = typed(payload.get("tool_name"), str, "")
    command = typed(typed(payload.get("tool_input"), dict, {}).get("command"), str, "")
    return tool.endswith(MCP_PR_CREATE) or GH_PR_CREATE.search(command) is not None


def branch_words(branch: object) -> str:
    return f"Branch `{branch}`" if isinstance(branch, str) and BRANCH_RE.fullmatch(branch) else "This branch"


def work_words(view: Mapping) -> str:
    """What the tree holds, or "" for nothing a PR could carry. Pure."""
    commits, dirty = typed(view.get("commits"), int, 0), typed(view.get("dirty"), int, 0)
    parts = []
    if commits:
        parts.append(f"{commits} commit{'' if commits == 1 else 's'}")
    if dirty:
        parts.append(f"{dirty} file{'' if dirty == 1 else 's'} not committed")
    return " and ".join(parts)


class PrAsks:
    """Who has been asked about which branch. `view` is the worktree plugin's `pull_request_view`, or None without it.
    `plain` says that a session's own process does not decide how its work ends. It is asked only about a tree that owes a PR."""

    def __init__(
        self,
        view: Callable[[str], dict | None],
        clock: Callable[[], float] = time.monotonic,
        plain: Callable[[str], bool] = lambda _session: True,
    ) -> None:
        self._view = view
        self._plain = plain
        self._clock = clock
        self._lock = threading.Lock()
        self._told: dict[str, set[tuple]] = {}
        #: Sessions whose running turn opened a PR itself.
        self._opened: set[str] = set()

    def note_tool(self, session: str, payload: Mapping) -> None:
        """Every main-thread `PreToolUse`: a regex over its command, and nothing unless it opens a PR."""
        if opens_pr(payload):
            with self._lock:
                self._opened.add(session)

    def at_stop(self, session: str, conversation: str, path: str | None) -> str | None:
        """What to answer this turn's `Stop` with, or None. Answering counts as asking."""
        started = self._clock()
        with self._lock:
            opened = session in self._opened
            self._opened.discard(session)
        view = self._owed(path)
        work = work_words(view) if view else ""
        if view is None or not work or not self._plain(session) or self._clock() - started > ANSWER_BUDGET_SECONDS:
            return None
        due = self._due(session, conversation, view)  # recorded even where the agent opened one itself: it was not asked
        return ASK.format(branch=branch_words(view.get("branch")), work=work) if due and not opened else None

    def at_prompt(self, session: str, conversation: str, path: str | None) -> str | None:
        """The same rule, ahead of the work, for a client whose `Stop` cannot be answered."""
        view = self._owed(path)
        if view is None or not self._plain(session) or not self._due(session, conversation, view):
            return None
        words = branch_words(view.get("branch"))
        return HINT.format(branch=words[0].lower() + words[1:])

    def _owed(self, path: str | None) -> dict | None:
        """The tree's view while it has no open PR."""
        view = self._view(path) if path else None
        return view if view is not None and view.get("open") is not True else None

    def _due(self, session: str, conversation: str, view: Mapping) -> bool:
        key = (conversation, view.get("branch"), view.get("pr"))
        with self._lock:
            told = self._told.setdefault(session, set())
            if key in told:
                return False
            told.add(key)
            return True

    def forget(self, session: str) -> None:
        with self._lock:
            self._told.pop(session, None)
            self._opened.discard(session)

    def rename(self, old: str, new: str) -> None:
        """The conversation goes on under `new`; what an earlier holder of that name was told goes."""
        with self._lock:
            told, opened = self._told.pop(old, None), old in self._opened
            self._told.pop(new, None)
            self._opened -= {old, new}
            if told is not None:
                self._told[new] = told
            if opened:
                self._opened.add(new)
