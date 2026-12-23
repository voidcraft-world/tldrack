"""The final review of a LEAD run: what the whole run came to, held against the whole plan, before the run ends.

`reviews.py` owns what a run may spend and how a call is reserved, sent and waited for. `review_evidence.py` owns the packet's
rules (secrets, cuts, omissions). This file owns WHAT a final review is about, and plugs in as `ReviewCallbacks.end`.

WHAT IT SAYS, AND WHO SAYS IT. Which step is merged, delivered but not merged, reported or missing is the bridge's own
finding, from the run's records and git. It is in the claims' own words (`1.2 [merged] …`), so the report distinguishes
them whatever the reviewer answers. The reviewer is asked whether each of those claims is true, whether the steps work together
(`combined`) and whether anything goes past what the operator authorized (`scope`). A missing step is claimed as missing: a
run that stopped early by choice is no defect, and work that did land under another step's name refutes the claim.

ONE READING IS THE REVISION. `_read` puts everything the claims rest on in text: the plan's words, the operator's boundary,
each delivered commit, its merge commit, each report's digest, the reviews of the steps, the open findings, and what the
base branch now holds of the files the run delivered. The digest of that is the revision `reviews.py` keys its row by. So a
second `end`, a restart and an end after a hold find the review that is there, and changed work is a new revision. A
merge by somebody else moves the digest only when it touched this run's files, and a tick of the plan never does.

READ THREE TIMES. Before the reservation; just before it is sent (`moved`: changed work is not sent); and after the wait. What
changed during the wait makes the report `stale`, in the review store, and stops nothing. The base is fetched for the first
and the last.

WHAT IT COSTS TO BE REFUSED. `service.py` asks `may_end` first, so a held run or one with open steps reaches nothing here.
A run that delivered nothing has nothing to check: its review ends `evidence_missing`, unsent.

ITS LIST OF CHANGED FILES is of every step the run delivered (`changed_files`: owned by `review_evidence.py` — see the note
there). It is not complete when a step's files cannot be read, or when a name was lost with a section that had no room. It is
not of the whole work when a plan step was done outside the run, when a step of the run ended with nothing on record, or when
a part of a branch landed before.

IT DECIDES NOTHING. `at_end` answers nothing. After it, `end` asks who leads the run and whether it may end, as if no review
had been. No verdict is read anywhere on the way to a merge, a close or an end.

THE FINDINGS OF ITS OWN REPORT are left out of the next reading: they would make every review that found something stale.
"""

from __future__ import annotations

import copy
import hashlib
import os
import re
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tldrack.findings import FindingPageRead, FindingRecord, FindingStore
from tldrack.lead.brief import scope_words
from tldrack.lead.close import merge_proof
from tldrack.lead.plan_link import plan_step_of
from tldrack.lead.reviews import FINAL, LeadReviews, ReviewEvent, RunEvidence
from tldrack.lead.runs import SCOPE_REGISTERED, SCOPE_WAVE, LeadRuns, outside_steps, scope_refusal
from tldrack.review_branch import whole_branch
from tldrack.review_evidence import (
    CONTEXT_LINES,
    PATCH_GIT,
    PATCH_SHAPE,
    REVIEW_EVIDENCE_MAX,
    TEXT_MAX_BYTES,
    EvidenceRefused,
    GitRunner,
    Omission,
    PinnedEvidence,
    _cut,
    _kind,
    _Part,
    _TooLarge,
    evidence_digest,
    keeps_secrets,
    one_line,
    own_hunks,
    pack,
    packet_issue,
    run_git,
    scrub,
)
from tldrack.review_store import ReviewStatus, ReviewStore
from tldrack.review_wire import REVIEW_TASKS_MAX, digest_of

Json = dict[str, Any]

MERGED, DELIVERED, REPORTED, MISSING = "merged", "delivered, not merged", "reported", "missing"

#: The git reads of one reading, and of one packet, stop after this long. What was not read by then is named.
READING_SECONDS = 40.0
#: Text of one packet, before JSON: tried in turn until it fits the wire's cap.
ROOMS = (200_000, 160_000, 120_000, 80_000, 40_000)
#: The most of `ROOMS[0]` the plan, the claims and the record may take. The rest is shared by the work itself.
PLAN_ROOM, CLAIMS_ROOM, RECORD_ROOM = 24_000, 72_000, 24_000
#: A cut section keeps at least this much, or is left out and counted.
SECTION_MIN = 128
#: Files of one step read one by one when its whole diff is past git's cap, and files of one step compared with the base now.
FILES_ONE_BY_ONE = 40
FILES_COMPARED = 500
NAMES_SHOWN = 12
FINDINGS_PER_SESSION = 20
#: How many of a worker's audits are looked through for one of what it delivered.
AUDITS_SEARCHED = 25


# ── One run step, one claim, one reading ──────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Work:
    """A run step that is over. `head` is the commit it delivered, `landed` the base's commit that brought it in."""

    id: str
    plan_step: str | None
    title: str
    kind: str
    standing: str
    why: str = ""
    head: str | None = None
    landed: str | None = None
    pr: str | None = None
    report: str | None = None
    report_text: str | None = None
    lineage: str | None = None

    @property
    def revision(self) -> str | None:
        """What a review of this step names, when it read what was delivered."""
        return self.head or (f"sha256:{self.report}" if self.report else None)

    def words(self) -> str:
        if self.standing == REPORTED:
            return f"{self.id} (report sha256:{self.report})"
        if self.standing == MISSING:
            return f"{self.id} ({self.why})"
        where = f", {self.pr}" if self.pr else ""
        landed = f", landed as {self.landed}" if self.landed else ""
        return f"{self.id} (commit {self.head}{landed}{where})"


@dataclass(frozen=True)
class _Claim:
    id: str
    line: str
    says: str
    asked: str = ""


@dataclass(frozen=True)
class _Piece:
    """One item of evidence before it is cut to its room: named sections, so what is cut is cut in each of them.
    `most` is the room it takes at the most; None shares what is left with the others."""

    kind: str
    label: str
    sections: tuple[tuple[str, str], ...]
    source: Mapping[str, Any]
    most: int | None = None

    @property
    def size(self) -> int:
        return sum(_bytes(name) + _bytes(text) + 2 for name, text in self.sections)


@dataclass
class _Reading:
    works: list[_Work]
    claims: list[_Claim] = field(default_factory=list)
    pieces: list[_Piece] = field(default_factory=list)
    omissions: list[Omission] = field(default_factory=list)
    #: What the base holds now of each merged step's files, as git names it.
    landed: list[str] = field(default_factory=list)
    #: Merged step → the files the base changed since.
    since: dict[str, list[str]] = field(default_factory=dict)
    #: A step of the plan was done outside this run.
    elsewhere: bool = False
    #: Git did not answer in time: this digest is no name for the work.
    late: bool = False

    @property
    def revision(self) -> str:
        lines = [f"{claim.id}\0{claim.line}\0{claim.says}" for claim in self.claims]
        lines += [f"{piece.label}\0{name}\0{text}" for piece in self.pieces for name, text in piece.sections]
        lines += ["\0".join(omission) for omission in self.omissions]
        return digest_of("\1".join([*lines, *self.landed]))

    @property
    def delivered(self) -> list[_Work]:
        return [work for work in self.works if work.standing != MISSING]


# ── Git, read only ────────────────────────────────────────────────────────────────────────────────────────────


class _Git:
    """Reads of the run's repository, all of them inside one time. What names two commits is kept: it cannot change."""

    def __init__(self, git: GitRunner, root: str | None, base: str, timer: Callable[[], float]) -> None:
        self._git, self.root, self._timer = git, root, timer
        self._ref = f"refs/remotes/origin/{base}"
        self._kept: dict[tuple[str, ...], bytes | None] = {}
        self._until = timer() + READING_SECONDS
        self.late = False

    def again(self) -> _Git:
        """For another reading, which may run beside this one: a time of its own, and what was kept."""
        other = copy.copy(self)
        other._until, other.late = self._timer() + READING_SECONDS, False
        return other

    def _ask(self, *args: str, keep: bool = True) -> bytes | None:
        if keep and args in self._kept:
            return self._kept[args]
        if self.root is None:
            return None
        if self._timer() >= self._until:
            self.late = True
            return None
        out = self._git(self.root, *args)
        if keep and out is not None:
            self._kept[args] = out
        return out

    def _sha(self, *args: str, keep: bool = True) -> str | None:
        said = (self._ask(*args, keep=keep) or b"").decode("ascii", "replace").strip()
        return said if re.fullmatch(r"[0-9a-f]{40}", said) else None

    def tip(self) -> str | None:
        return self._sha("rev-parse", "--verify", self._ref, keep=False)

    def holds(self, tip: str, commit: str) -> bool:
        return self._ask("merge-base", "--is-ancestor", commit, tip) is not None

    def span(self, work: _Work, tip: str | None) -> tuple[str, str] | None:
        """The two commits between which this step's own change stands, or None: what its pull request showed, whether it was
        merged, squashed or rebased, and with nothing the base brought in between."""
        assert work.head is not None
        parent = self._sha("rev-parse", "--verify", f"{work.landed}^1") if work.landed else tip
        fork = self._sha("merge-base", work.head, parent) if parent is not None else None
        if fork is not None and fork != work.head:
            return fork, work.head
        return (parent, work.landed) if parent is not None and work.landed else None

    def whole(self, work: _Work, span: tuple[str, str], tip: str | None, files: Sequence[str]) -> bool:
        """Whether `files`, what is between the two commits of `span`, is all this step's branch ever delivered."""
        return tip is not None and span[1] == work.head and whole_branch(self._ask, tip, *span, files)

    def files(self, span: tuple[str, str]) -> list[str] | None:
        out = self._ask("diff", "--name-only", "-z", "--no-renames", *span, "--")
        return [os.fsdecode(path) for path in out.split(b"\0") if path] if out is not None else None

    def changed(self, before: str, after: str, paths: Sequence[str]) -> tuple[str, list[str]] | None:
        """Which of `paths` differ between two commits: git's own lines, with every blob's id, and the names."""
        out = self._ask("diff", "--raw", "-z", "--no-abbrev", "--no-renames", before, after, "--", *paths)
        if out is None:
            return None
        return out.decode("utf-8", "replace"), [os.fsdecode(path) for path in out.split(b"\0")[1::2]]

    def patches(self, span: tuple[str, str], paths: Sequence[str]) -> dict[str, str | None]:
        """Each path's hunks. None: git shows none (a binary file, a mode), or could not be read."""
        whole = self._parts(span, paths)
        if whole is None:  # past git's cap: file by file, so one huge file hides no other
            each = {path: (self._parts(span, [path]) or {}).get(path) for path in paths[:FILES_ONE_BY_ONE]}
            return {path: each.get(path) for path in paths}
        return {path: whole.get(path) for path in paths}

    def _parts(self, span: tuple[str, str], paths: Sequence[str]) -> dict[str, str] | None:
        """The hunks of `paths` themselves: owned by review_evidence.py `own_hunks` — see the note there. None: git printed no
        diff that can be used."""
        out = self._ask(*PATCH_GIT, "diff", *PATCH_SHAPE, f"-U{CONTEXT_LINES}", *span, "--", *paths)
        if out is None:
            return None
        return {path: "".join(hunks) for path, hunks in own_hunks(out.decode("utf-8", "replace"), paths).items()}


# ── Text to its room ──────────────────────────────────────────────────────────────────────────────────────────


def _bytes(text: str) -> int:
    return len(text.encode("utf-8", "replace"))


def _shares(sizes: Sequence[int], room: int) -> list[int]:
    """`room` split so that the small ones are whole and the large ones are cut to the same size."""
    out, left = [0] * len(sizes), max(0, room)
    for done, at in enumerate(sorted(range(len(sizes)), key=sizes.__getitem__)):
        out[at] = min(sizes[at], left // (len(sizes) - done))
        left -= out[at]
    return out


def _fold(piece: _Piece, room: int) -> tuple[str, int]:
    """A piece's text in about `room` bytes, and how many of its sections are not whole."""
    kept = list(piece.sections)
    # What each section needs at the least: its name, and all of a short text or the start and end of a long one.
    least = [_bytes(name) + 2 + min(_bytes(text), SECTION_MIN) for name, text in kept]
    while len(kept) > 1 and sum(least[: len(kept)]) > room:
        kept.pop()
    shares = _shares([_bytes(text) for _, text in kept], room - sum(_bytes(name) + 2 for name, _ in kept))
    out, short = [], len(piece.sections) - len(kept)
    for (name, text), share in zip(kept, shares, strict=True):
        shown, cut = _cut(text, max(share, SECTION_MIN), tail_only=False)
        short += cut
        out.append(f"{name}\n{shown}" if name else shown)
    return "\n".join(out), short


def _packed(target: Json, claims: Sequence[_Claim], pieces: Sequence[_Piece], left: _Part, *, whole: bool) -> tuple[Json, Json]:
    """The wire's packet, in the largest of `ROOMS` that fits it. `left` is what was left out before."""
    tasks = [(claim.id, claim.line) for claim in claims]
    for room in ROOMS:
        own = {at: min(piece.size, piece.most * room // ROOMS[0]) for at, piece in enumerate(pieces) if piece.most is not None}
        rest = [at for at in range(len(pieces)) if at not in own]
        shares = _shares([pieces[at].size for at in rest], room - sum(own.values()))
        rooms = {**own, **dict(zip(rest, shares, strict=True))}
        part = _Part(omissions=list(left.omissions), hides=left.hides)
        for at, piece in enumerate(pieces):
            text, short = _fold(piece, min(rooms[at], TEXT_MAX_BYTES[piece.kind] - 1024))
            if short:
                part.leave_out(piece.kind, piece.label, "truncated")
            part.add(piece.kind, piece.label, text, piece.source)
            if piece.kind in ("change", "test"):  # each section is a file, and its name goes with it
                part.hides |= not {name for name, _ in piece.sections} <= set(part.items[-1].text.split("\n"))
        try:
            return pack(target, tasks, [part], over="run", whole=whole)
        except _TooLarge:
            continue
    raise EvidenceRefused("needs_scope", "evidence_too_large", "The run does not fit one review")


def _label(text: str) -> str:
    return one_line(scrub(text)) or "unnamed"


def _names(paths: Sequence[str]) -> str:
    more = f" and {len(paths) - NAMES_SHOWN} more" if len(paths) > NAMES_SHOWN else ""
    return ", ".join(paths[:NAMES_SHOWN]) + more


# ── The review ────────────────────────────────────────────────────────────────────────────────────────────────


class FinalReview:
    """`reviews` is asked for when it is needed: it is built with this callback in it. `checkout(run, fetch)` is the main
    checkout of the run's repository, its base fetched first when asked. `store` is None on a bridge with no reviewer."""

    def __init__(
        self,
        runs: LeadRuns,
        reviews: Callable[[], LeadReviews],
        store: ReviewStore | None,
        findings: FindingStore,
        *,
        plan_of: Callable[[object], dict | None],
        findings_on: Callable[[], bool],
        checkout: Callable[[Mapping[str, Any], bool], str | None],
        git: GitRunner = run_git,
        clock: Callable[[], float] = time.time,
        timer: Callable[[], float] = time.monotonic,
    ) -> None:
        self._runs, self._reviews, self._store, self._findings = runs, reviews, store, findings
        self._plan_of, self._findings_on, self._checkout = plan_of, findings_on, checkout
        self._git, self._clock, self._timer = git, clock, timer

    def at_end(self, event: ReviewEvent) -> None:
        """`ReviewCallbacks.end`: review the run once for what it is now, and wait for that."""
        run_id, reviews = event.run["id"], self._reviews()
        git = _Git(self._git, self._checkout(event.run, True), event.run["base"], self._timer)
        first = self._read(run_id, git)
        reserved = reviews.reserve_review(run_id, FINAL, first.revision)
        if reserved is None:
            return
        reviews.send_review(reserved, lambda: self._evidence(run_id, first, git))
        ended = reviews.wait_review(reserved)
        if not reserved.new or ended.get("review") is None or self._store is None:
            return
        self._checkout(event.run, True)
        now = self._read(run_id, git.again())
        if not now.late and now.revision != first.revision:
            stale = {"state": "stale", "checked_at": self._clock(), "moved": "revision", "now": now.revision}
            self._store.mark_freshness(ended["review"], stale)

    # ── Reading the run ──

    def _read(self, run_id: str, git: _Git) -> _Reading:
        run = self._runs.run(run_id)
        approval = run["reviews"]
        found = self._plan_of(approval["plan_key"])
        plan: Json = found["plan"] if found is not None else {"title": "", "steps": []}
        steps = self._runs.steps(run_id)
        reading = _Reading([self._work(run_id, step, plan) for step in steps])
        base = run["base"]
        self._claim_steps(reading, run, plan, base)
        whole: list[tuple[str, str]] = [
            ("", f"{plan['title']}\n{plan.get('summary') or ''}"),
            ("Authorized:", scope_words(run.get("scope"))),
        ]
        if plan.get("rules"):
            whole.append(("Rules for every step:", str(plan["rules"])))
        self._add(reading, "request", "The plan, and what the operator authorized", whole, {"from": "plan"}, PLAN_ROOM)
        told = [(f"## {claim.id}: {claim.line}\nClaim: {claim.says}", claim.asked) for claim in reading.claims]
        self._add(reading, "tasks", "What this run is said to have done", told, {"from": "run", "run": run_id}, CLAIMS_ROOM)
        self._read_base(reading, base, git)
        record = self._record(reading, run, plan, steps)
        self._add(reading, "artifact", "The run's record: merged, delivered and missing", record, {"from": "run"}, RECORD_ROOM)
        self._read_reviews(reading, run, approval["choice"]["steps"])
        self._read_findings(reading, run)
        for work in reading.delivered:
            if work.standing == REPORTED:
                self._add_report(reading, work)
        delivered = {work.plan_step for work in reading.delivered}
        reading.elsewhere = any(step["state"] == "done" and step["id"] not in delivered for step in plan["steps"])
        reading.late = git.late
        return reading

    @staticmethod
    def _add(
        reading: _Reading,
        kind: str,
        label: str,
        sections: Sequence[tuple[str, str]],
        source: Mapping[str, Any],
        most: int | None = None,
    ) -> None:
        """A piece with its secrets out before anything is cut."""
        clean = tuple((scrub(name), scrub(text)) for name, text in sections)
        if clean != tuple(sections):
            reading.omissions.append((kind, _label(label), "secret"))
        reading.pieces.append(_Piece(kind, _label(label), clean, source, most))

    def _work(self, run_id: str, step: Mapping[str, Any], plan: Mapping[str, Any]) -> _Work:
        about = {
            "id": step["step_id"],
            "plan_step": plan_step_of(step, plan),
            "title": step["title"],
            "kind": step["kind"],
            "lineage": step.get("worker_lineage"),
        }
        if step["state"] != "closed":
            said = (self._runs.last_event(run_id, step["step_id"], "abandoned") or {}).get("detail")
            reason = said.get("reason") if isinstance(said, Mapping) else None
            return _Work(**about, standing=MISSING, why=f"{step['state']}: {reason}" if reason else step["state"])
        if step["kind"] == "report":
            return _Work(**about, standing=REPORTED, report=step["report_sha256"], report_text=_saved_report(step))
        proof, closed = merge_proof(step), step.get("close_facts") or {}
        if proof is not None:
            return _Work(**about, standing=MERGED, head=proof["head"], landed=proof["commit"], pr=proof["url"])
        head = closed.get("claim") or closed.get("merged_head")
        if not head:
            return _Work(**about, standing=MISSING, why="closed with no commit on record")
        return _Work(**about, standing=DELIVERED, head=head, pr=closed.get("pr"))

    # ── The claims ──

    def _claim_steps(self, reading: _Reading, run: Mapping[str, Any], plan: Mapping[str, Any], base: str) -> None:
        """One claim for every plan step this run was to deliver or did, one for each step outside the plan, and the two
        about the whole run. What is somebody else's (done before, dropped, past the boundary) is in the record alone."""
        by_step: dict[str | None, list[_Work]] = {}
        for work in reading.works:
            by_step.setdefault(work.plan_step, []).append(work)
        made: list[_Claim] = []
        missing: list[_Claim] = []
        for step in plan["steps"]:
            works = by_step.get(step["id"], [])
            standing = _standing(works)
            if standing == MISSING and _not_asked(run, step, works):
                continue
            asked = "\n".join(f"{name}: {step[key]}" for key, name in _ASKED if step.get(key))
            line = f"{step['id']} [{standing}] {step['title']}"
            claim = _Claim(_slug("step", step["id"]), _label(line), _says(standing, works, base), asked)
            (missing if standing == MISSING else made).append(claim)
        for work in by_step.get(None, []):
            if work.standing != MISSING:
                line = f"{work.id} [{work.standing}, no step of the plan] {work.title}"
                made.append(_Claim(_slug("run", work.id), _label(line), _says(work.standing, [work], base)))
        about = []
        if any(work.kind == "change" for work in reading.delivered):
            says = (
                "The steps work together as the plan says: none breaks, undoes or contradicts another, and nothing the plan "
                "needs between two of them is left out."
            )
            about.append(_Claim("combined", "The delivered steps work together as the plan says", says))
        if reading.delivered:
            says = f"Everything the run delivered is inside what the operator authorized: {scope_words(run.get('scope'))}."
            about.append(_Claim("scope", "Nothing goes past what the operator authorized", says))
        claims = [*about, *made, *missing]
        if len(claims) > REVIEW_TASKS_MAX:
            reading.omissions.append(("tasks", f"{len(claims) - REVIEW_TASKS_MAX} more claims of this run", "too_large"))
        reading.claims = _distinct(claims[:REVIEW_TASKS_MAX])

    # ── What the bridge knows of it ──

    def _read_base(self, reading: _Reading, base: str, git: _Git) -> None:
        """What the base holds now of each merged step's files. Its own commit is no part of the revision."""
        merged = [work for work in reading.works if work.standing == MERGED]
        tip = git.tip() if merged else None
        for work in merged:
            landing = work.landed or work.head
            span = git.span(work, tip) if tip is not None else None
            files = git.files(span) if span is not None else None
            if tip is None or landing is None or files is None or not git.holds(tip, landing):
                reading.omissions.append(("change", f"What {base} holds of step {work.id} now", "unreadable"))
                reading.landed.append(f"{work.id} unread")
                continue
            if len(files) > FILES_COMPARED:
                reading.omissions.append(("change", f"What {base} holds of every file of step {work.id}", "too_large"))
            changed = git.changed(landing, tip, files[:FILES_COMPARED]) if files else ("", [])
            if changed is None:
                reading.omissions.append(("change", f"What {base} holds of step {work.id} now", "unreadable"))
            raw, names = changed if changed is not None else ("unread", [])
            reading.landed.append(f"{work.id} {raw}")
            if names:
                reading.since[work.id] = names

    def _record(
        self, reading: _Reading, run: Mapping[str, Any], plan: Mapping[str, Any], steps: Sequence[Mapping[str, Any]]
    ) -> list[tuple[str, str]]:
        titles = {step["id"]: step["title"] for step in plan["steps"]}

        def told(work: _Work) -> str:
            what = f"{work.plan_step} {titles[work.plan_step]}" if work.plan_step else work.title
            return f"- {what}: {work.words()}"

        of = {kind: [work for work in reading.works if work.standing == kind] for kind in (MERGED, DELIVERED, REPORTED, MISSING)}
        done = {work.plan_step for work in reading.delivered}
        tried = {step["id"]: [work for work in reading.works if work.plan_step == step["id"]] for step in plan["steps"]}
        excused = {step["id"]: _not_asked(run, step, tried[step["id"]]) for step in plan["steps"] if step["id"] not in done}
        lines = {
            "Merged": [told(work) for work in of[MERGED]],
            f"Delivered, not merged ({run['base']} does not have it)": [told(work) for work in of[DELIVERED]],
            "Reported": [told(work) for work in of[REPORTED]],
            "Missing": [told(work) for work in of[MISSING] if work.plan_step in excused and excused[work.plan_step] is None]
            + [
                f"- {step['id']} {step['title']}: no step of the run took it"
                for step in plan["steps"]
                if not tried[step["id"]] and excused[step["id"]] is None
            ],
        }
        outside, beyond = outside_steps(run, steps), []
        for step, work in zip(steps, reading.works, strict=True):
            why = (
                scope_refusal(run, step)
                or outside.get(work.id)
                or ("the plan names no such step" if not work.plan_step else None)
            )
            if why is not None and work.standing != MISSING:
                beyond.append(f"- {work.id} {work.title}: {why}")
        lines["Outside the plan, or past the operator's boundary"] = beyond
        lines["Not this run's"] = [
            f"- {step['id']} {step['title']}: {why}" for step in plan["steps"] if (why := excused.get(step["id"])) is not None
        ]
        lines[f"Changed on {run['base']} after it landed"] = [
            f"- {step}: {_names(names)}" for step, names in reading.since.items()
        ]
        head = ("", f"Run {run['id']}: {run['title']}\nBase branch: {run['base']}")
        return [head, *((f"{name}: {len(told_)}", "\n".join(told_)) for name, told_ in lines.items())]

    def _add_report(self, reading: _Reading, work: _Work) -> None:
        label = f"The report of step {work.id}"
        if work.report_text is None:
            reading.omissions.append(("artifact", _label(label), "unreadable"))
        else:
            self._add(reading, "artifact", label, [("", work.report_text)], {"from": "report", "step": work.id})

    def _read_reviews(self, reading: _Reading, run: Mapping[str, Any], chosen: Sequence[str]) -> None:
        """The newest report on exactly what each step delivered, a press of the operator's or a chosen step's. One of older
        work, and a chosen step with none, are named and never used."""
        if self._store is None:
            return
        view = self._reviews().view(run) or {"summaries": []}
        of_run: dict[str, list[str]] = {}
        for said in view["summaries"]:
            if said["target"]["kind"] == "step" and said.get("review"):
                of_run.setdefault(said["target"]["step"], []).append(said["review"])
        for work in reading.delivered:
            audits = {
                audit.id: audit
                for audit in (*self._audits_of(work), *map(self._store.status, of_run.get(work.plan_step or "", ())))
                if audit is not None and audit.counts is not None
            }
            newest = sorted(audits.values(), key=lambda audit: -audit.seq)
            current = next((audit for audit in newest if audit.target["revision"] == work.revision), None)
            label = f"The review of step {work.id}"
            if current is not None:
                self._add(reading, "artifact", label, self._review_text(current), {"from": "review", "review": current.id})
            elif newest:
                older = newest[0].target["revision"].removeprefix("sha256:")[:12]
                reading.omissions.append(("artifact", f"{label}: stale, it read {older} and not what was delivered", "missing"))
            elif work.plan_step in chosen:
                reading.omissions.append(("artifact", f"{label}: it was chosen, and none has a report", "missing"))

    def _audits_of(self, work: _Work) -> Sequence[ReviewStatus]:
        assert self._store is not None
        return self._store.history(work.lineage, limit=AUDITS_SEARCHED).reviews if work.lineage else ()

    def _review_text(self, audit: ReviewStatus) -> list[tuple[str, str]]:
        assert self._store is not None
        report = self._store.detail(audit.id).report or {"tasks": [], "coverage": [], "concerns": []}
        said = {task["id"]: task["text"] for task in report["tasks"]}
        held = [f"- {said[entry['task']]}: {entry['verdict']}. {entry['checked']}" for entry in report["coverage"]]
        concerns = [
            f"- {concern['kind']} at {concern['location']}: {concern['description']} Impact: {concern['impact']}"
            for concern in report["concerns"]
        ]
        about = f"Another review ({audit.model}) of {audit.target['revision']}, before this one."
        return [("", about), ("Concerns:", "\n".join(concerns) or "none"), ("Verdicts:", "\n".join(held))]

    def _read_findings(self, reading: _Reading, run: Mapping[str, Any]) -> None:
        """What was reported in this run's sessions and is not settled. Its text is read only while the switch is on."""
        label = "Findings of this run that are not settled"
        if not self._findings_on():
            reading.omissions.append(("artifact", f"{label}: Shared memory is off", "missing"))
            return
        whose = {run["lead_identity"]: "the lead", **{work.lineage: f"step {work.id}" for work in reading.works if work.lineage}}
        told: list[tuple[str, str]] = []
        for lineage, who in whose.items():
            for state in ("open", "deferred"):
                page = self._findings.page(FindingPageRead(state=state, lineage=lineage, limit=FINDINGS_PER_SESSION))
                if page.next_before is not None:
                    reading.omissions.append(("artifact", _label(f"Older {state} findings of {who}"), "too_large"))
                told += [_finding_text(finding, who) for finding in page.findings if finding.made.get("turn") != run["id"]]
        if told:
            self._add(reading, "artifact", label, told, {"from": "findings"})

    # ── The packet ──

    def _evidence(self, run_id: str, reading: _Reading, git: _Git) -> RunEvidence:
        """The reading, with the changes themselves: they are read from commits it names, so they are no part of its digest."""
        if reading.late or not reading.delivered:
            raise EvidenceRefused("stale_target", "evidence_missing", "The run has nothing that can be checked")
        run, git = self._runs.run(run_id), git.again()
        left = _Part(omissions=list(reading.omissions))
        work, whole = self._changes(reading, git, left)
        since = self._since(reading, run["base"], git, left)
        pieces = [*reading.pieces, *since, *work]
        for piece in pieces[REVIEW_EVIDENCE_MAX:]:
            left.leave_out(piece.kind, piece.label, "too_large")
            left.hides |= piece.kind in ("change", "test")
        pieces = pieces[:REVIEW_EVIDENCE_MAX]
        target = {
            "lineage": run["lead_identity"],
            # No conversation and no turn holds a whole run, so neither is claimed: its freshness is this file's to say.
            "conversation": run_id,
            "turn": run_id,
            "scope": "turn",
            "revision": reading.revision,
        }
        whole = whole and not reading.elsewhere and all(work.standing != MISSING for work in reading.works)
        packet, provenance = _packed(target, reading.claims, pieces, left, whole=whole)
        if packet_issue(packet) is not None:
            raise EvidenceRefused("stale_target", "evidence_missing", "The run's evidence is not a packet")
        pinned = PinnedEvidence(packet, evidence_digest(packet["evidence"]), provenance, self._clock())

        def moved() -> bool:
            now = self._read(run_id, git.again())
            return now.late or now.revision != reading.revision

        return RunEvidence(pinned, _label(run.get("lead_session") or run_id), moved)

    def _changes(self, reading: _Reading, git: _Git, left: _Part) -> tuple[list[_Piece], bool]:
        """What each change step changed: its code and its tests apart, while there is a place for both. And whether that is all
        their branches ever delivered."""
        works = [work for work in reading.delivered if work.head is not None]
        apart = len(reading.pieces) + 1 + 2 * len(works) <= REVIEW_EVIDENCE_MAX
        tip, out, whole = git.tip(), [], True
        for work in works:
            span = git.span(work, tip)
            files = git.files(span) if span is not None else None
            what = f"{work.plan_step or work.id} ({work.standing})"
            if span is None or files is None:
                left.leave_out("change", _label(f"What step {what} changed"), "unreadable")
                left.hides = True
                continue
            whole = whole and git.whole(work, span, tip, files)
            kinds: dict[str, list[tuple[str, str]]] = {}
            for path, text in self._shown(git, span, files, f"step {work.id}", left):
                kinds.setdefault(_kind(path) if apart else "change", []).append((f"=== {path}", text))
            source = {"from": "commit", "commit": span[1], "since": span[0]}
            for kind, sections in kinds.items():
                name = "The tests" if kind == "test" else "The change"
                out.append(_Piece(kind, _label(f"{name} of step {what}"), tuple(sections), source))
        if works:
            left.leave_out("test_result", "What the test runs of the steps printed", "missing")
        return out, whole

    def _since(self, reading: _Reading, base: str, git: _Git, left: _Part) -> list[_Piece]:
        """What the base changed in a merged step's files after it landed: where one step undoes another, or a revert is."""
        tip, sections = git.tip(), []
        landing = {work.id: work.landed or work.head for work in reading.works}
        for step, names in reading.since.items():
            start = landing[step]
            if tip is None or start is None:
                continue
            for path, text in self._shown(git, (start, tip), names, f"{base} after step {step}", left):
                sections.append((f"=== {path}, since step {step} landed", text))
        source = {"from": "commit", "commit": tip or ""}
        return (
            [_Piece("change", f"What {base} changed in delivered files after they landed", tuple(sections), source)]
            if sections
            else []
        )

    @staticmethod
    def _shown(git: _Git, span: tuple[str, str], paths: Sequence[str], of: str, left: _Part) -> list[tuple[str, str]]:
        """Each file's hunks with its secrets out. A file that keeps secrets is never asked for."""

        def leave_out(path: str, reason: str) -> None:
            label = _label(f"{path}, {of}")
            left.leave_out(_kind(path), label, reason)
            left.hides |= label != f"{path}, {of}"

        for path in paths:
            left.name(path)
            if keeps_secrets(path):
                leave_out(path, "secret")
        safe = [path for path in paths if not keeps_secrets(path)]
        out = []
        for path, text in (git.patches(span, safe) if safe else {}).items():
            if text is None:
                leave_out(path, "unreadable")
                continue
            clean = scrub(text)
            if clean != text:
                leave_out(path, "secret")
            out.append((scrub(path), clean))
        return out


# ── Words ─────────────────────────────────────────────────────────────────────────────────────────────────────

_ASKED = (("change", "Change"), ("test", "Test"), ("done_when", "Done when"), ("notes", "Notes"))


def _standing(works: Sequence[_Work]) -> str:
    """A plan step's: not merged while any of its work is not."""
    there = {work.standing for work in works}
    return next((standing for standing in (DELIVERED, MERGED, REPORTED) if standing in there), MISSING)


def _not_asked(run: Mapping[str, Any], step: Mapping[str, Any], works: Sequence[_Work]) -> str | None:
    """Why this run owes nothing for a plan step it did not deliver, or None: it is missing."""
    if step["state"] == "done":
        return "done outside this run"
    if step["state"] == "dropped":
        return "dropped from the plan"
    scope = run.get("scope") or {}
    inside = {SCOPE_WAVE: step["id"] in scope.get("plan_steps", ()), SCOPE_REGISTERED: bool(works)}
    return None if inside.get(str(scope.get("kind")), True) else "past the operator's boundary"


def _says(standing: str, works: Sequence[_Work], base: str) -> str:
    of = {
        kind: "; ".join(work.words() for work in works if work.standing == kind)
        for kind in (MERGED, DELIVERED, REPORTED, MISSING)
    }
    if standing == MERGED:
        return f"What this step asked for is on {base}, and nothing that landed later undid it: {of[MERGED]}."
    if standing == DELIVERED:
        merged = f" Merged of it: {of[MERGED]}." if of[MERGED] else ""
        return (
            f"What this step asked for is done, and {base} does not have it, because this is not merged: {of[DELIVERED]}.{merged}"
        )
    if standing == REPORTED:
        return f"The saved report answers what this step asked: {of[REPORTED]}."
    return f"This run delivered nothing for this step: {of[MISSING] or 'no step of the run took it'}."


def _slug(prefix: str, name: str) -> str:
    return f"{prefix}-{re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')}"[:28].rstrip("-")


def _distinct(claims: Iterable[_Claim]) -> list[_Claim]:
    """Every claim under an id of its own: `1.2` and `1-2` are two steps."""
    seen: dict[str, _Claim] = {}
    for claim in claims:
        name, more = claim.id, 2
        while name in seen:
            name, more = f"{claim.id}-{more}", more + 1
        seen[name] = _Claim(name, claim.line, claim.says, claim.asked)
    return list(seen.values())


def _saved_report(step: Mapping[str, Any]) -> str | None:
    """The bridge's copy of a step's report, or None when it is gone or is not the one recorded."""
    try:
        data = Path(step["report_path"]).read_bytes()
    except (OSError, TypeError):
        return None
    return data.decode("utf-8", "replace") if hashlib.sha256(data).hexdigest() == step["report_sha256"] else None


def _finding_text(finding: FindingRecord, who: str) -> tuple[str, str]:
    made = finding.made
    return f"- {finding.id} ({finding.state}), from {who}:", f"{made['description']}\nImpact: {made['impact']}"


def end_words(view: Mapping[str, Any] | None) -> tuple[Json, str] | None:
    """The newest final review of a run's view and what its lead is told of it at the end, or None when there is none."""
    said = next((said for said in (view or {}).get("summaries", ()) if said["target"]["kind"] == FINAL), None)
    if said is None:
        return None
    counts = said.get("counts")
    what = said["state"] if said["state"] == "finished" else f"{said['state']} ({said.get('reason') or 'not over yet'})"
    if counts:
        what += f": {counts['defects']} defects, {counts['unproven']} unproven, {counts['improvements']} improvements"
    if said.get("stale"):
        what += ". It is stale: the work changed while it was read"
    where = f" The operator reads it as {said['review']}." if said.get("review") else ""
    return dict(said), f"The final review is {what}.{where} It only advises: it changed no merge, no close and not this end."
