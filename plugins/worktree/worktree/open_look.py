"""Did the repository's list of open pull requests change since it was last read? The cheap look between two turns of the
open-PR watch (`harbor.PR_OPEN_WATCH_SECONDS`), every `harbor.PR_OPEN_LOOK_SECONDS`.

── Why it costs next to nothing ───────────────────────────────────────────
It is a conditional request: the ETag of the last answer goes back as `If-None-Match`, and GitHub answers `304 Not Modified`
with no list while nothing changed. A 304 to a request with an `Authorization` header, which every one of `gh` is, does not
count against the primary rate limit:
https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api#use-conditional-requests
(read 2026-12-29, and tried: three of them cost 0 points). GraphQL, which `gh pr list` asks, has no such answer. A list that did
change costs one point. GitHub does not say whether a 304 counts towards the SECONDARY limits. Those are 900 points a minute
and an endpoint, and this is six requests at most.

── What an answer may do ──────────────────────────────────────────────────
Start the index's own refresh sooner, and nothing else. A pull request that left the open list may have merged or have been
closed: the refresh says which, and only then does a row change. A comment or a label also makes a new list. It is no news: only
a pull request that came, went or took commits is, and only while the index does not say so already (`OpenLook.news`).

── When it stands back ────────────────────────────────────────────────────
Any answer that is not one of the two, a `Retry-After`, a rate limit with less than a fifth left (every other tool on this login
spends from it too) and a list too long for one page: then the once-a-minute watch is alone again for `REST_SECONDS` at least,
as before this existed. The ETag and the last list are kept in memory only, and no log line holds any of either.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable, Iterable

from worktree.branches import is_full_oid

#: One page, the most GitHub gives. A list that fills it may have been cut, and a number missing from it proves nothing.
PAGE_MAX = 100

#: Seconds before `gh` is given up on. It holds the PR index's one slot meanwhile, so this is far below what a refresh may take.
TIMEOUT_SECONDS = 15

#: How long it stands back at least, and at most whatever a header asks for.
REST_SECONDS, REST_MAX_SECONDS = 600.0, 3600.0

#: An ETag goes back on a command line exactly as it came, so only what is one goes.
_ETAG = re.compile(r'(?:W/)?"[!#-~]{1,200}"')
_STATUS = re.compile(r"HTTP/[\d.]+ (\d{3})\b")

#: One open pull request: its number and the commit at its head.
Pull = tuple[int, str]


def _headers(text: str) -> tuple[int | None, dict[str, str], str]:
    """What `gh api -i` printed → `(status, headers, body)`. The status is read here and never off the exit code: a 304
    makes that 1, as every failure does."""
    head, _blank, body = text.replace("\r\n", "\n").partition("\n\n")
    first, *lines = head.split("\n")
    said = _STATUS.match(first)
    pairs = (line.partition(":") for line in lines)
    return (int(said[1]) if said else None), {name.strip().lower(): value.strip() for name, _colon, value in pairs}, body


def _number(value: str | None) -> int | None:
    return int(value) if value is not None and value.isascii() and value.isdigit() else None


def _pulls(body: str) -> dict[Pull, str] | None:
    """The filtered list → `{(number, head): branch}`, or None when it is no such list."""
    try:
        rows = json.loads(body)
        found = {(number, head): branch for number, branch, head in rows}
    except (ValueError, TypeError):
        return None
    whole = all(type(number) is int and is_full_oid(head) and isinstance(branch, str) for (number, head), branch in found.items())
    return found if whole else None


class OpenLook:
    """One repository's look: when it is due, what it asks, and what it made of the answer. `due`, `started` and `watched` are
    asked by request threads; `news` runs in the one PR job there is at a time (`WorktreePlugin._start_pr_job`)."""

    def __init__(self, every: float, clock: Callable[[], float], wall: Callable[[], float] = time.time) -> None:
        self.every = every
        self._clock, self._wall = clock, wall
        self._lock = threading.Lock()
        self._after = 0.0
        self._etag: str | None = None
        self._seen: dict[Pull, str] | None = None

    def due(self) -> bool:
        with self._lock:
            return self.every > 0 and self._clock() >= self._after

    def started(self) -> None:
        """The next one. A poll comes a little after the look was due, and that little is taken off the next wait: a page that
        polls every 5 s would otherwise look every 15."""
        with self._lock:
            now = self._clock()
            self._after = now + self.every - min(now - self._after, self.every / 2)

    def watched(self) -> None:
        """The watch has just asked for the same list."""
        with self._lock:
            self._after = max(self._after, self._clock() + self.every)

    def command(self) -> list[str]:
        """Runs with `cwd` = the repo, as `pr_merge.build_merge_command` does."""
        path = f"repos/{{owner}}/{{repo}}/pulls?state=open&per_page={PAGE_MAX}"
        same = ["-H", f"If-None-Match: {self._etag}"] if self._etag else []
        return ["gh", "api", "-i", path, "--jq", "[.[]|[.number,.head.ref,.head.sha]]", *same]

    def rest(self, seconds: float = 0.0) -> None:
        with self._lock:
            self._after = self._clock() + min(max(seconds, REST_SECONDS), REST_MAX_SECONDS)

    def news(
        self, text: str, prs: dict[str, dict], numbers: frozenset[int], waiting: Iterable[str]
    ) -> tuple[bool, str | None, float]:
        """`command`'s output → `(is there something the index `prs` does not say?, why it stands back, how long GitHub asked
        to be left alone)`. The first answer has none before it: then `numbers`, the PRs being drawn, and the branches `waiting` for
        one are what is looked for, as the watch does."""
        status, headers, body = _headers(text)
        retry_after = min(_number(headers.get("retry-after")) or 0, REST_MAX_SECONDS)
        left, limit = _number(headers.get("x-ratelimit-remaining")), _number(headers.get("x-ratelimit-limit"))
        low = left is not None and limit is not None and left * 5 < limit
        until_reset = max(0.0, (_number(headers.get("x-ratelimit-reset")) or 0) - self._wall()) if low else 0.0
        why = None
        if status not in (200, 304):
            why = f"HTTP {status}" if status else "no answer"
        elif retry_after or low:
            why = "Retry-After" if retry_after else "rate limit low"
        pulls = _pulls(body) if status == 200 else None
        if status == 200 and why is None and (pulls is None or len(pulls) >= PAGE_MAX):
            why = "no list" if pulls is None else f"{PAGE_MAX} or more open"
        if why is not None:
            self.rest(max(retry_after, until_reset))
        if pulls is None or len(pulls) >= PAGE_MAX:
            return False, why, retry_after
        shown = {(pr["number"], pr.get("head_oid")) for pr in prs.values() if pr.get("state") == "open"}
        if self._seen is None:
            wanted = set(waiting)
            turned = {pull for pull in shown if pull[0] in numbers} | {pull for pull, branch in pulls.items() if branch in wanted}
        else:
            turned = self._seen.keys() ^ pulls.keys()
        etag = headers.get("etag", "")
        self._seen, self._etag = pulls, etag if _ETAG.fullmatch(etag) else None
        return any((pull in shown) != (pull in pulls) for pull in turned), why, retry_after
