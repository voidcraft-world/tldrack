"""A session's pull requests: which it has, and the packet a reviewer gets of one.

WHY BESIDE THE BRANCH AND THE TURN. Both of those are read where the session stands now. A session that merged its work and went
back to the main checkout stands on no branch, and beside others: all that was left to review was its last reply. Its pull
request still says what it delivered, whoever works in the checkout since, and GitHub's own record of the checks proves what the
reply can only claim. So it is offered whether or not the turn is over, and in a checkout that others share.

WHICH. The ones its conversation linked (`transcript.fold_pr_links`), and the ones a `gh pr create` of it answered with, which is
all there is of a Codex session. Only those of the repository its checkout came from: no other's commits are here. Merged and
open ones stand first, then those it made itself, then the newest: a demonstration that was closed unmerged is not its work.
A request names a number, and one the conversation does not have is refused.

WHAT A REVIEWER GETS. Everything the operator typed in the conversation, the title and description, one difference per file from
where the branch left its base to its head, and every check with its result; only where GitHub has none, the newest test runs of
the conversation, which can be of other work. What does not fit is left out by name, documents and lock files before code. Not the
rest of the transcript: that is what the agent says of its own work, and mostly the output of tools. The commits are read from
the local git (`review_evidence.delivered_change`), so nothing is fetched and a secret is taken out as from any packet, under another name too. Only
the title, the state, the head and the checks come from GitHub, through `gh`.

THE TARGET. The revision is the head commit. The turn is `pr-<number>`, which is no turn of the transcript: a later prompt does
not make the review of a merged pull request another one, and only a new head does.

`whole_work` is always false: a conversation can ask for more than one pull request, so a file missing from this one may be in
another. `complete` is false when GitHub counts more changed files than the local commits show.

READ ONLY, and nothing here logs.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import partial
from typing import Any

from tldrack.fixes.landed import ORIGIN_RE
from tldrack.lead.merge import PR_URL_RE, SHA_RE, checks_of
from tldrack.review_branch import fork_of
from tldrack.review_evidence import (
    REVIEW_EVIDENCE_MAX,
    EvidenceRefused,
    Latest,
    PinnedEvidence,
    ReviewSources,
    _add_conversation_runs,
    _asked_of_branch,
    _Conversation,
    _conversation_of,
    _entries_of,
    _live_row,
    _NoTurn,
    _Part,
    _Record,
    _record_of,
    _Session,
    _session_of,
    _TooLarge,
    delivered_change,
    evidence_digest,
    one_line,
    pack_to_fit,
    packet_issue,
    path_label,
    scrub,
)
from tldrack.review_wire import REVIEW_PULL_TURN_RE

Json = dict[str, Any]
#: One `gh` call and its time limit, as (exit code, stdout): `lead/merge.py` `run_gh`.
Gh = Callable[[list[str], float], "tuple[int, str]"]

#: Pull requests in one offer.
REVIEW_PULLS_MAX = 8
REVIEW_PULL_STATES = ("open", "merged", "closed")
#: Why a pull request that the session has is not offered.
REVIEW_PULL_UNREAD = ("github", "commits", "too_large")

GH_SECONDS = 12.0
#: How long what GitHub said is shown in an offer. A start asks again.
KEPT_SECONDS = 60.0
FIELDS = "number,title,body,state,headRefName,headRefOid,baseRefName,changedFiles,statusCheckRollup"

_CREATE_RE = re.compile(r"\bgh\s+pr\s+create\b")
#: Changed files that say least about whether the code is right: prose, data and what a tool writes.
_LESS_RE = re.compile(r"(?:\.(?:md|mdx|rst|txt|svg|json|lock|snap|csv|html)|(?:^|/)LICENSE)$", re.IGNORECASE)
#: Places in a packet for what is no changed file: the messages, the description and the checks or the runs.
OTHER_ITEMS = 24
_SKIPPED = frozenset({"SKIPPED", "NEUTRAL"})


@dataclass(frozen=True)
class Check:
    name: str
    #: `passed`, `failed`, `pending` or `skipped`.
    result: str
    seconds: int | None


@dataclass(frozen=True)
class Pull:
    """One pull request, as GitHub has it."""

    number: int
    title: str
    body: str
    state: str
    head: str
    base: str
    files: int
    checks: tuple[Check, ...]

    def count(self, result: str) -> int:
        return sum(check.result == result for check in self.checks)


@dataclass(frozen=True)
class _Told:
    """A session's conversation as it stands, its running turn too, and the pull requests in it."""

    session: _Session
    root: str
    slug: str
    conversation: _Conversation
    record: _Record
    #: The newest first.
    numbers: tuple[int, ...]
    made: frozenset[int]


@dataclass(frozen=True)
class _Packed:
    packet: Json
    provenance: Json
    commits: int
    files: int


class _Unread(Exception):
    """The pull request cannot be reviewed: `reason` is one of REVIEW_PULL_UNREAD."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class PullReviews:
    """The three calls of `review_evidence.py`, for the scope `pull_request`."""

    sources: ReviewSources
    gh: Gh
    clock: Callable[[], float] = time.monotonic
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _kept: dict[tuple[str, int], tuple[float, Pull]] = field(default_factory=dict)

    def offer(self, lineage: str, latest: Latest) -> Json:
        """What an offer has of pull requests: `pulls`, and `pulls_unread` for the ones that cannot be. Neither when there
        is none. EvidenceRefused (`unknown_session`) when no live session has that lineage."""
        told = self._told(lineage)
        if told is None or not told.numbers:
            return {}
        numbers = told.numbers[:REVIEW_PULLS_MAX]
        with ThreadPoolExecutor(max_workers=len(numbers)) as pool:
            read = list(pool.map(lambda number: self._offered(told, number, latest), numbers))
        unread = [one for one in read if "reason" in one]
        pulls = [one for one in read if "reason" not in one]
        pulls.sort(key=lambda one: (one["state"] == "closed", not one["made"]))  # stable, so the newest of each stays first
        return {**({"pulls": pulls} if pulls else {}), **({"pulls_unread": unread} if unread else {})}

    def _offered(self, told: _Told, number: int, latest: Latest) -> Json:
        try:
            pull = self._pull(told.slug, number, KEPT_SECONDS)
            packed = self._packed(told, pull)
        except _Unread as unread:
            return {"number": number, "reason": unread.reason}
        target = packed.packet["target"]
        checks = {name: pull.count(name) for name in ("passed", "failed", "pending")}
        return {
            "target": target,
            "number": number,
            "title": one_line(scrub(pull.title)) or f"Pull request {number}",
            "state": pull.state,
            "made": number in told.made,
            "base": path_label(pull.base),
            "commits": packed.commits,
            "files": packed.files,
            "checks": checks if pull.checks else None,
            "tasks": len(packed.packet["tasks"]),
            "leaves_out": packed.packet["omissions"],
            "latest": latest(target),
        }

    def collect(self, target: Mapping[str, str]) -> PinnedEvidence:
        """The packet of an offered pull request, pinned. Its commits never move, so one reading is enough; what GitHub says of
        its head is asked anew. An EvidenceRefused carries no offer: the caller has it."""
        told, number = self._told(target["lineage"]), pull_number(target)
        if told is None or number not in told.numbers or told.session.conversation != target["conversation"]:
            raise EvidenceRefused("stale_target", "evidence_missing", "The session has no such pull request")
        try:
            pull = self._pull(told.slug, number, 0)
            if pull.head != target["revision"]:
                raise EvidenceRefused("stale_target", "evidence_changed", "The pull request has new commits since it was offered")
            packed = self._packed(told, pull)
        except _Unread as unread:
            said = {
                "github": ("evidence_missing", "GitHub did not say what the pull request is"),
                "commits": ("evidence_missing", "The commits of the pull request are not in this checkout"),
                "too_large": ("evidence_too_large", "The pull request does not fit one review"),
            }
            reason, message = said[unread.reason]
            raise EvidenceRefused("stale_target", reason, message) from None
        return PinnedEvidence(packed.packet, evidence_digest(packed.packet["evidence"]), packed.provenance, self.sources.clock())

    def freshness(self, target: Mapping[str, str]) -> Json:
        """Whether its head is still the commit that was reviewed (`review_freshness_schema`)."""
        checked_at, number = self.sources.clock(), pull_number(target)
        unknown = {"state": "unknown", "checked_at": checked_at}
        try:
            place = self._place(target["lineage"])
            if place is None or number is None:
                return unknown
            head = self._pull(place[2], number, 0).head
        except (EvidenceRefused, _Unread):
            return unknown
        if head == target["revision"]:
            return {"state": "current", "checked_at": checked_at}
        return {"state": "stale", "checked_at": checked_at, "moved": "revision", "now": head}

    # ── The session's ──

    def _place(self, lineage: str) -> tuple[_Session, str, str] | None:
        """The session, its checkout, and `owner/name` of where that came from."""
        try:
            session = _session_of(self.sources, _live_row(list(self.sources.rows()), lineage), lineage)
        except _NoTurn:
            return None
        if not session.git or session.root is None:
            return None
        origin = self.sources.git(session.root, "remote", "get-url", "origin")
        named = ORIGIN_RE.fullmatch((origin or b"").decode("utf-8", "replace").strip())
        return (session, session.root, named[1]) if named else None

    def _told(self, lineage: str) -> _Told | None:
        place = self._place(lineage)
        if place is None:
            return None
        session, root, slug = place
        try:
            entries, clipped = _entries_of(session)
        except _NoTurn:
            return None
        record = _record_of(entries)
        conversation = _conversation_of(entries, record, session.opening, clipped=clipped)
        made = [
            int(number)
            for command in record.commands
            if command.text is not None and _CREATE_RE.search(command.command)
            for repo, number in PR_URL_RE.findall(command.text)
            if repo.lower() == slug.lower()
        ]
        linked = [link["number"] for link in self._links(session) if link["repo"].lower() == slug.lower()]
        numbers = tuple(dict.fromkeys([*linked, *reversed(made)]))
        # The ones it made come first, so that a session which looked at many others still has its own offered.
        ordered = sorted(numbers, key=lambda number: number not in made)
        return _Told(session, root, slug, conversation, record, tuple(ordered), frozenset(made))

    def _links(self, session: _Session) -> Sequence[Mapping[str, Any]]:
        """The tracker follows no rollout: what it has under a Codex session's name is another conversation's."""
        return () if session.rollout is not None else self.sources.transcripts.pr_links(session.name)

    # ── GitHub's ──

    def _pull(self, slug: str, number: int, max_age: float) -> Pull:
        key = (slug, number)
        with self._lock:
            kept = self._kept.get(key)
        if kept is not None and self.clock() - kept[0] < max_age:
            return kept[1]
        code, out = self.gh(["gh", "pr", "view", str(number), "--repo", slug, "--json", FIELDS], GH_SECONDS)
        pull = pull_of(out) if code == 0 else None
        if pull is None or pull.number != number:
            raise _Unread("github")
        with self._lock:
            self._kept[key] = (self.clock(), pull)
        return pull

    # ── The packet ──

    def _packed(self, told: _Told, pull: Pull) -> _Packed:
        git, root, head = self.sources.git, told.root, pull.head
        base = None
        if git(root, "cat-file", "-e", f"{head}^{{commit}}") is not None:
            base = fork_of(git, root, f"refs/remotes/origin/{pull.base}", head, None)
        if base is None:
            raise _Unread("commits")
        try:
            change, files = delivered_change(git, root, base, head, told.record.edits)
        except EvidenceRefused:
            raise _Unread("commits") from None
        if len(files) < pull.files:  # a renamed file is two here and one there, so more is no doubt
            change.leave_out("change", f"{pull.files - len(files)} changed files that only GitHub has", "missing")
            change.hides = True
        change, less = _apart(change)
        asked, _ = _asked_of_branch(told.conversation)
        said = _Part()
        kind, name = "reply" if asked.items else "request", f"Pull request #{pull.number}"
        words = f"{pull.title}\n\n{pull.body}".strip() or name
        said.add(kind, f"{name}: its title and description, as the author wrote them", words, {"from": "github"})
        target = {
            "lineage": told.session.lineage,
            "conversation": told.session.conversation,
            "turn": f"pr-{pull.number}",
            "scope": "pull_request",
            "revision": head,
        }
        parts = [asked, said, change, less, _checks_part(pull) if pull.checks else self._runs(told, pull)]
        fit = partial(pack_to_fit, target, _tasks(pull.number), parts, over="pull_request", whole=False)
        try:
            try:
                packet, provenance = fit(less)
            except _TooLarge:
                packet, provenance = fit(change)
        except _TooLarge:
            raise _Unread("too_large") from None
        if packet_issue(packet) is not None:
            raise _Unread("commits")
        counted = git(root, "rev-list", "--count", "--no-merges", f"{base}..{head}") or b"0"
        return _Packed(packet, dict(provenance), int(counted.decode("ascii", "replace").strip() or 0), len(files))

    def _runs(self, told: _Told, pull: Pull) -> _Part:
        part = _Part()
        part.leave_out("test_result", f"GitHub's checks of pull request #{pull.number}", "missing")
        _add_conversation_runs(part, told.record.commands, told.record.edits, clipped=told.conversation.clipped)
        return part


def pull_number(target: Mapping[str, str]) -> int | None:
    named = REVIEW_PULL_TURN_RE.fullmatch(target["turn"])
    return int(named[1]) if named else None


def _tasks(number: int) -> list[tuple[str, str]]:
    """The claims. The first question an operator has is whether it is broken, so that one stands first."""
    return [
        ("correct", f"Pull request #{number} brings in no bug: nothing it changes is wrong, unhandled or broken by the change"),
        ("asked", f"Pull request #{number} does what the operator asked for, in what it sets out to do"),
        ("described", f"Pull request #{number} does what its title and description say"),
    ]


def _apart(change: _Part) -> tuple[_Part, _Part]:
    """The code, and the files that go first when not all fits. Room is left for the packet's other items: past it the
    smallest files are only named."""
    while len(change.items) > REVIEW_EVIDENCE_MAX - OTHER_ITEMS:
        least = min(change.items, key=lambda item: (not _LESS_RE.search(item.label), len(item.text)))
        change.items.remove(least)
        change.leave_out(least.kind, least.label, "too_large")
    less = _Part([item for item in change.items if _LESS_RE.search(item.label)])
    return replace(change, items=[item for item in change.items if not _LESS_RE.search(item.label)]), less


def _checks_part(pull: Pull) -> _Part:
    part, label = _Part(), f"GitHub's checks of pull request #{pull.number}"
    counts = ", ".join(f"{pull.count(result)} {result}" for result in ("passed", "failed", "pending", "skipped"))
    worst = {"failed": 0, "pending": 1, "passed": 2, "skipped": 3}  # a long list is cut at its start, so what failed is last
    lines = [
        f"{check.result}: {check.name}"
        + (f" ({check.seconds // 60}:{check.seconds % 60:02d})" if check.seconds is not None else "")
        for check in sorted(pull.checks, key=lambda check: (-worst[check.result], check.name))
    ]
    text = "\n".join([*lines, f"Read from GitHub, at commit {pull.head}: {counts}."])
    part.add("test_result", label, text, {"from": "github", "commit": pull.head})
    return part


def pull_of(text: str) -> Pull | None:
    """`gh pr view --json FIELDS`, or None for anything else. Pure."""
    try:
        view = json.loads(text)
    except ValueError:
        return None
    if not isinstance(view, dict):
        return None
    number, head, files = view.get("number"), view.get("headRefOid"), view.get("changedFiles")
    state = str(view.get("state") or "").lower()
    if isinstance(number, bool) or not isinstance(number, int) or not isinstance(head, str) or not SHA_RE.fullmatch(head):
        return None
    if state not in REVIEW_PULL_STATES or not isinstance(view.get("baseRefName"), str) or not view["baseRefName"]:
        return None
    rollup = view.get("statusCheckRollup")
    checks = [_check(one) for one in rollup if isinstance(one, dict)] if isinstance(rollup, list) else []
    return Pull(
        number,
        str(view.get("title") or ""),
        str(view.get("body") or ""),
        state,
        head,
        view["baseRefName"],
        files if isinstance(files, int) and not isinstance(files, bool) else 0,
        tuple(checks),
    )


def _check(one: Mapping[str, Any]) -> Check:
    """What counts as failed or pending: owned by `lead/merge.py` `checks_of` — see the note there."""
    read = checks_of([one])
    result = "failed" if read["failing"] else "pending" if read["pending"] else "passed"
    if result == "passed" and str(one.get("conclusion") or "").upper() in _SKIPPED:
        result = "skipped"
    name = one_line(" / ".join(str(part) for part in (one.get("workflowName"), one.get("name") or one.get("context")) if part))
    return Check(name or "a check", result, _seconds(one) if result in ("passed", "failed") else None)


def _seconds(one: Mapping[str, Any]) -> int | None:
    try:
        began, ended = (
            datetime.fromisoformat(str(one.get(name)).replace("Z", "+00:00")) for name in ("startedAt", "completedAt")
        )
        took = int((ended - began).total_seconds())
    except (TypeError, ValueError):
        return None
    return took if took >= 0 else None
