"""`POST /fixes/landed`: has each fix on a page landed? GitHub says so, through the operator's own `gh`.

LANDED MEANS ON THE DEFAULT BRANCH, for a pull request and for a commit alike, so both end in one question: is this commit
an ancestor of `HEAD`, which on GitHub is the default branch? A pull request that merged into another branch is `open` until
its merge commit is there, which is never when that branch is squashed or rebased. So `answers` tells the two apart (ELSEWHERE) for a
job that waits. The words of the route are `schemas/src/fixes.ts`'s, which have none for it.

NOTHING IS ASKED UNLESS A PAGE ASKS, the finisher checks a problem or lesson PR (`finish.py`), a queued job waits for one
(`pull_waits.py`), or a session asks to resolve what it says has landed (`finding_routes.py`). There is no timer here. What was answered is kept in memory: `landed` for good, anything
else for `PAUSE_SECONDS`, after which the next read asks again. A restart forgets it, which costs one more read.

A READ IS BOUNDED THREE WAYS: `ASKED_MAX` links, `CALLS_AT_ONCE` calls, and `READ_SECONDS` in all, past which no call can run
because none starts that could. One read asks at a time, so the bounds hold for the bridge and not for each tab. What was not
reached is `later`, is not kept, and goes first in the next read. A missing `gh`, a missing login or a spent rate limit is
true of every link, so it ends the asking.

A LINK IS DATA. Only what FIX_PULL_RE and FIX_COMMIT_RE take out of it reaches `gh`: an owner that cannot start with a dash, a
name, a number, a hash. It is an argument list, never a shell, and every call names github.com, so a `GH_HOST` in the bridge's
environment cannot send it elsewhere. What `gh` printed about a failure becomes a reason and goes no further.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable, Iterable
from typing import Any, NamedTuple, Protocol

from tldrack.findings import FINDING_REVISION_RE, FindingRefused, is_fix_ref
from tldrack.fixes.requests import is_repository
from tldrack.fixes.wire import FIX_COMMIT_RE, FIX_LINKS_MAX, FIX_PULL_RE
from tldrack.lead.close import PROOF_FIELDS, Runner, read_pr, run_git
from tldrack.lead.merge import GH_MISSING, GH_TIMED_OUT

ASKED_MAX = 50
CALLS_AT_ONCE = 6
CALL_SECONDS = 10.0
READ_SECONDS = 30.0
PAUSE_SECONDS = 60.0
#: Before something that is waited for is asked about again: see `next_pause`.
FIRST_PAUSE, LAST_PAUSE = 15.0, 15 * 60.0
#: Answers held in memory. Past it the oldest goes, and is asked again if a page still shows it.
KEPT_MAX = 5000

#: `gh`'s own exit code for "log in first".
_GH_NEEDS_LOGIN = 4
_SIGNED_OUT_RE = re.compile(r"\bHTTP 401\b|gh auth login", re.IGNORECASE)
_SPENT_RE = re.compile(r"rate limit|\bHTTP 429\b", re.IGNORECASE)
#: Not there, or not for this login: GitHub does not say which. 422 is a hash it holds no commit for.
_NOT_READABLE_RE = re.compile(r"\bHTTP (?:403|404|410|422|451)\b|Could not resolve to a", re.IGNORECASE)
ORIGIN_RE = re.compile(
    r"(?:https://(?:[^/@\s]*@)?github\.com/|git@github\.com:|ssh://git@github\.com/)"
    r"([A-Za-z0-9][A-Za-z0-9_-]{0,99}/(?!\.{1,2}(?:/|$))[A-Za-z0-9._-]{1,100}?)(?:\.git)?/?"
)


class GitHub(Protocol):
    """lead/merge.py `run_gh`: one call as (exit code, stdout), or (code, the end of its error)."""

    def __call__(self, argv: list[str], timeout: float) -> tuple[int, str]: ...


class Answer(NamedTuple):
    state: str
    reason: str | None = None


class Change(NamedTuple):
    """What to ask GitHub about. `repository` is `owner/name`, or None for a commit of which only the hash is known."""

    kind: str
    repository: str | None
    which: str


LANDED, OPEN, CLOSED = Answer("landed"), Answer("open"), Answer("closed")
#: Merged into another branch, and not on the default one. `answers` alone says it.
ELSEWHERE = Answer("elsewhere")


def unknown(reason: str) -> Answer:
    return Answer("unknown", reason)


def next_pause(same_for: float) -> float:
    """How long what GitHub has answered the same for so long is left alone: a quarter of that time, inside the two bounds."""
    return min(max(same_for / 4, FIRST_PAUSE), LAST_PAUSE)


class _Unanswered(Exception):
    """A question GitHub did not answer. `everywhere`: no other link would be answered either."""

    def __init__(self, reason: str, *, everywhere: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        self.everywhere = everywhere


def fix_change(ref: str) -> Change | Answer:
    """What a fix's `ref` names, or why it is nothing to ask about. The twin of `fix_change` in schemas/src/fixes.ts."""
    pull = FIX_PULL_RE.fullmatch(ref)
    if pull is not None:
        return Change("pull", f"{pull[1]}/{pull[2]}", pull[3])
    commit = FIX_COMMIT_RE.fullmatch(ref)
    if commit is not None:
        return Change("commit", f"{commit[1]}/{commit[2]}", commit[3])
    if FINDING_REVISION_RE.fullmatch(ref):
        return unknown("not_a_change") if ref.startswith("sha256:") else Change("commit", None, ref)
    return unknown("not_a_change" if ref.startswith("https://github.com/") else "not_github")


def landed_request(body: object) -> list[tuple[str, str | None]]:
    """Each (ref, repository) of a request, in its order, or FindingRefused `invalid`: these routes share a refusal's shape."""
    fixes = body.get("fixes") if isinstance(body, dict) and set(body) == {"fixes"} else None
    if not isinstance(fixes, list) or not 1 <= len(fixes) <= FIX_LINKS_MAX:
        raise FindingRefused("invalid", f"a read of what has landed takes fixes, 1 to {FIX_LINKS_MAX} of them, and nothing else")
    asked = []
    for fix in fixes:
        if not isinstance(fix, dict) or not {"ref"} <= set(fix) <= {"ref", "repository"}:
            raise FindingRefused("invalid", "a fix to ask about takes ref, at most repository, and nothing else")
        if not is_fix_ref(fix["ref"]):
            raise FindingRefused("invalid", "a fix is an https link, a commit or a digest")
        if "repository" in fix and not is_repository(fix["repository"]):
            raise FindingRefused("invalid", "repository is the key of a repository the bridge serves")
        asked.append((fix["ref"], fix.get("repository")))
    if len(set(asked)) != len(asked):
        raise FindingRefused("invalid", "a fix is asked about once")
    return asked


class LandedFixes:
    def __init__(
        self,
        gh: GitHub,
        root_of: Callable[[str], str | None],
        *,
        keys: Callable[[], Iterable[str]] = tuple,
        git: Runner = run_git,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """`root_of` is the main checkout of a repository the bridge serves, by its key (lead/service.py `repository_root`), and `keys`
        names them all."""
        self._gh = gh
        self._root_of = root_of
        self._keys = keys
        self._git = git
        self._clock = clock
        self._asking = threading.Lock()
        self._lock = threading.Lock()  # guards _answers
        self._answers: OrderedDict[Change, tuple[Answer, float]] = OrderedDict()

    def read(self, body: object) -> dict[str, Any]:
        """A 200's body, or FindingRefused with nothing asked."""
        asked = landed_request(body)
        end = self._clock() + READ_SECONDS
        named = {ref: fix_change(ref) for ref, _repository in asked}
        bare = {repository for ref, repository in asked if named[ref][:2] == ("commit", None)}
        slugs = {repository: self._slug(repository) for repository in bare}
        about = [_placed(named[ref], slugs.get(repository)) for ref, repository in asked]
        said = self._answer(dict.fromkeys(each for each in about if isinstance(each, Change)), end)
        answers = [each if isinstance(each, Answer) else said.get(each, unknown("later")) for each in about]
        answers = [OPEN if answer == ELSEWHERE else answer for answer in answers]
        return {
            "fixes": [
                {"ref": ref, "state": answer.state, "reason": answer.reason}
                for (ref, _repository), answer in zip(asked, answers, strict=True)
            ]
        }

    def slug(self, repository: str) -> str | None:
        """`owner/name` of a served repository, or None when it is not on GitHub or nobody can say."""
        found = self._slug(repository)
        return found if isinstance(found, str) else None

    def serves(self, link: str) -> bool:
        """Whether a pull request or a commit is in a repository that this bridge serves. GitHub is not asked."""
        change = fix_change(link)
        named = change.repository if isinstance(change, Change) else None
        return named is not None and any((self.slug(key) or "").lower() == named.lower() for key in self._keys())

    def state(self, link: str) -> str:
        """What became of one pull request or commit, in the wire's words (`finish.py`)."""
        return str(self.read({"fixes": [{"ref": link}]})["fixes"][0]["state"])

    def unproven(self, link: str) -> str | None:
        """Why GitHub does not show that this fix has landed in a repository of the rack, or None when it does: what a session's
        word is held to, of a problem (`finding_routes.py`) and of a lesson (`lessons/service.py`)."""
        if not self.serves(link):
            return "not_served"
        state = self.state(link)
        if state == "landed":
            return None
        return "unproven" if state == "unknown" else "not_landed"

    def answers(self, links: Iterable[str]) -> dict[str, Answer]:
        """What became of each of these, in one read and as far as that goes (`pull_waits.py`)."""
        end = self._clock() + READ_SECONDS
        about = {link: _placed(fix_change(link), None) for link in links}
        said = self._answer(dict.fromkeys(each for each in about.values() if isinstance(each, Change)), end)
        return {link: each if isinstance(each, Answer) else said.get(each, unknown("later")) for link, each in about.items()}

    def _slug(self, repository: str | None) -> str | Answer:
        """`owner/name` of a served repository's origin on GitHub. The key alone never reaches git."""
        root = self._root_of(repository) if repository is not None else None
        if root is None:
            return unknown("no_repository")
        code, url = self._git(["git", "-C", root, "remote", "get-url", "origin"])
        if code:
            return unknown("failed")
        origin = ORIGIN_RE.fullmatch(url)
        return origin[1] if origin is not None else unknown("not_github")

    def _answer(self, wanted: Iterable[Change], end: float) -> dict[Change, Answer]:
        """What is kept, and what GitHub says of the rest, as far as this read goes."""
        wanted = list(wanted)
        said, rest = self._kept(wanted)
        if not rest or not self._asking.acquire(timeout=max(0.0, end - CALL_SECONDS - self._clock())):
            return said
        try:
            said, rest = self._kept(wanted)  # the read that was waited for may have asked about these
            fresh = _Asking(self._gh, self._clock, end).ask(rest[:ASKED_MAX])
            self._keep(fresh)
            return said | fresh
        finally:
            self._asking.release()

    def _kept(self, wanted: list[Change]) -> tuple[dict[Change, Answer], list[Change]]:
        """(the answers that still hold, the rest: never asked first, then the longest ago, so that none is starved)."""
        now = self._clock()
        with self._lock:
            held = {change: self._answers[change] for change in wanted if change in self._answers}
        said = {change: answer for change, (answer, at) in held.items() if answer == LANDED or now - at < PAUSE_SECONDS}
        rest = [change for change in wanted if change not in said]
        return said, sorted(rest, key=lambda change: held[change][1] if change in held else float("-inf"))

    def _keep(self, fresh: dict[Change, Answer]) -> None:
        now = self._clock()
        with self._lock:
            for change, answer in fresh.items():
                if answer.reason != "later":
                    self._answers[change] = (answer, now)
                    self._answers.move_to_end(change)
            while len(self._answers) > KEPT_MAX:
                self._answers.popitem(last=False)


def _placed(change: Change | Answer, slug: str | Answer | None) -> Change | Answer:
    """`change` with the repository a bare commit is in. GitHub's names ignore case, so the kept answers do too."""
    if isinstance(change, Answer):
        return change
    where = change.repository or slug
    if where is None or isinstance(where, Answer):
        return where or unknown("no_repository")
    return change._replace(repository=where.lower())


class _Asking:
    """One read's questions to GitHub, held to its end."""

    def __init__(self, gh: GitHub, clock: Callable[[], float], end: float) -> None:
        self._gh = gh
        self._clock = clock
        self._end = end
        self._over: _Unanswered | None = None
        self._queue: deque[Change] = deque()
        self._said: dict[Change, Answer] = {}

    def ask(self, changes: list[Change]) -> dict[Change, Answer]:
        self._queue.extend(changes)
        # Daemon threads and no executor: an executor is joined at exit, so a bridge told to stop would first finish the queue.
        threads = [threading.Thread(target=self._work, daemon=True) for _ in range(min(CALLS_AT_ONCE, len(changes)))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return self._said

    def _work(self) -> None:
        while True:
            try:
                change = self._queue.popleft()
            except IndexError:
                return
            try:
                self._said[change] = self._one(change)
            except _Unanswered as why:
                if why.everywhere:
                    self._over = why
                self._said[change] = unknown(why.reason)
            except Exception:  # noqa: BLE001 - an answer nobody foresaw is one unknown link, not a failed page
                self._said[change] = unknown("failed")

    def _one(self, change: Change) -> Answer:
        if change.kind == "commit":
            return self._on_default_branch(change.repository, change.which)
        pull = read_pr(
            self._call("pr", "view", change.which, "--repo", f"github.com/{change.repository}", "--json", PROOF_FIELDS)
        )
        state = pull["state"] if pull is not None else None
        if state == "OPEN":
            return OPEN
        if state == "CLOSED":
            return CLOSED
        if pull is None or state != "MERGED" or pull["commit"] is None:
            return unknown("failed")
        on_default = self._on_default_branch(change.repository, pull["commit"])
        return ELSEWHERE if on_default == OPEN else on_default

    def _on_default_branch(self, repository: str | None, commit: str) -> Answer:
        path = f"repos/{repository}/compare/HEAD...{commit}?per_page=1"
        picked = "{status, base: .merge_base_commit.sha}"
        found = json.loads(self._call("api", "--hostname", "github.com", "--method", "GET", path, "--jq", picked))
        if found["status"] in ("behind", "identical"):
            # A short hash may also be a branch's name, and GitHub would have compared that.
            return LANDED if found["base"].startswith(commit) else unknown("failed")
        return OPEN if found["status"] in ("ahead", "diverged") else unknown("failed")

    def _call(self, *args: str) -> str:
        if self._over is not None:
            raise _Unanswered(self._over.reason)
        if self._clock() + CALL_SECONDS > self._end:
            raise _Unanswered("later")
        code, out = self._gh(["gh", *args], CALL_SECONDS)
        if code == 0:
            return out
        if code == GH_MISSING:
            raise _Unanswered("no_gh", everywhere=True)
        if out == GH_TIMED_OUT:
            raise _Unanswered("too_slow")
        if code == _GH_NEEDS_LOGIN or _SIGNED_OUT_RE.search(out):
            raise _Unanswered("signed_out", everywhere=True)
        if _SPENT_RE.search(out):
            raise _Unanswered("failed", everywhere=True)
        raise _Unanswered("not_readable" if _NOT_READABLE_RE.search(out) else "failed")
