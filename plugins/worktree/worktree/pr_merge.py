"""Can an open pull request be merged as it stands? One word per PR, asked of GitHub.

── Why the PR index cannot say ────────────────────────────────────────────
`gh pr list` (branches.py `PR_LIST_FIELDS`) says a PR is open. An open PR is two different jobs: one
that merges at a press waits for the operator, and one with a conflict or a red check waits for its
agent. Drawn alike, the operator opens each on GitHub to find out which it is, and with ten worktrees
that is the work the rack exists to remove. So the rack's FIX PR and MERGE filters
(`ui/src/engine/terminal/pr-stage.ts`) read this word.

── What it costs ──────────────────────────────────────────────────────────
One GraphQL request for ALL the open PRs of the checked-out branches, a turn of the open-PR watch
(`harbor.PR_OPEN_WATCH_SECONDS`): measured at one rate-limit point and 0.7 s. It names each PR by
number and reads GitHub's own rolled-up check state. `gh pr list --json statusCheckRollup` would list
every check of every open PR in the repository for the same answer.

── What it never claims ───────────────────────────────────────────────────
GitHub works out `mergeable` lazily: the first question after a push answers UNKNOWN. That, a missing
`gh`, a refused request and an answer older than `STALE_SECONDS` are all None: unknown, never "ready".
The words live in memory only. They describe GitHub a minute ago, and a restart asks again.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterable

#: What an open PR waits for, worst first: `merge_word` answers the first that holds.
CONFLICT, FAILING, CHANGES, DRAFT = "conflict", "failing", "changes", "draft"
RUNNING, REVIEW, BEHIND, BLOCKED, READY = "running", "review", "behind", "blocked", "ready"

#: How long an answer stands once nothing renews it (`gh` logged out, the network gone).
STALE_SECONDS = 600.0

#: PRs named in one request. A rack checks out far fewer; past this the rest read unknown.
NUMBERS_MAX = 100

_FRAGMENT = (
    "fragment m on PullRequest{number state isDraft mergeable mergeStateStatus reviewDecision "
    "commits(last:1){nodes{commit{statusCheckRollup{state}}}}}"
)


def build_merge_command(numbers: Iterable[int]) -> list[str]:
    """Runs with `cwd` = the repo: gh fills `{owner}` and `{repo}` from its remotes."""
    asked = sorted(set(numbers))[:NUMBERS_MAX]
    prs = " ".join(f"p{number:d}:pullRequest(number:{number:d}){{...m}}" for number in asked)
    query = f"query($owner:String!,$name:String!){{repository(owner:$owner,name:$name){{{prs}}}}} {_FRAGMENT}"
    return ["gh", "api", "graphql", "-F", "owner={owner}", "-F", "name={repo}", "-f", f"query={query}"]


def _rollup(pr: dict) -> str | None:
    """The head commit's rolled-up check state, or None (no checks, or a shape not asked for)."""
    try:
        state = pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["state"]
    except (KeyError, IndexError, TypeError):
        return None
    return state if isinstance(state, str) else None


def merge_word(pr: dict) -> str | None:
    """One PR of the answer as its word, or None when GitHub has not worked it out. Pure."""
    merge, status, checks, review = pr.get("mergeable"), pr.get("mergeStateStatus"), _rollup(pr), pr.get("reviewDecision")
    if merge == "CONFLICTING" or status == "DIRTY":
        return CONFLICT
    if checks in ("FAILURE", "ERROR"):
        return FAILING
    if review == "CHANGES_REQUESTED":
        return CHANGES
    if pr.get("isDraft") is True:
        return DRAFT
    if checks in ("PENDING", "EXPECTED"):
        return RUNNING
    if review == "REVIEW_REQUIRED":
        return REVIEW
    if status in ("BEHIND", "BLOCKED"):
        return BEHIND if status == "BEHIND" else BLOCKED
    return READY if merge == "MERGEABLE" else None


def parse_merge_words(text: object) -> dict[int, str | None] | None:
    """`build_merge_command`'s output → `{number: word}` for the PRs still open, or None when it is no answer.

    Read whatever gh's exit code was: a PR that is gone makes it 1, with every other PR's data still there."""
    try:
        body = json.loads(text) if isinstance(text, str) else None
        found = body["data"]["repository"] if isinstance(body, dict) else None
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(found, dict):
        return None
    words: dict[int, str | None] = {}
    for pr in found.values():
        number = pr.get("number") if isinstance(pr, dict) else None
        if isinstance(number, int) and not isinstance(number, bool) and pr.get("state") == "OPEN":
            words[number] = merge_word(pr)
    return words


class MergeWords:
    """The last answer, whole: each one replaces the one before, so a merged PR's word goes with it."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._lock = threading.Lock()
        self._clock = clock
        self._words: dict[int, str | None] = {}
        self._taken = 0.0

    def replace(self, words: dict[int, str | None]) -> bool:
        """True when a PR that is still open waits for something else than it did, as `get` would have said it."""
        before = {number: self.get(number) for number in words}
        with self._lock:
            self._words, self._taken = dict(words), self._clock()
        return before != words

    def get(self, number: object) -> str | None:
        with self._lock:
            if not isinstance(number, int) or self._clock() - self._taken > STALE_SECONDS:
                return None
            return self._words.get(number)
