"""Reviews, joined: one start becomes one attempt, one report or a reason, and its confirmed defects become findings.

THE WIRE is `schemas/src/reviews.ts`. Each part owns its why: the evidence `review_evidence.py` and
`review_pulls.py`, the launch `reviewer.py`,
what is kept `review_store.py`, the findings `findings.py`. This file owns the order between them and what `/reviews`
answers. The guards that need the request itself (Host, Origin, the decision secret) are `main.py` § Reviews.

OFF BY DEFAULT. `on` is the operator's switch (`features.py` `adversarial_review`), asked on every request and, through the
setup, before each launch (`reviewer.py`). Off, the capability says `off` and every other route refuses with it, before a
transcript, git or the login file is touched. Only the automatic reviews' view and their daily limit answer all the same. Switching it off ends what runs (`switched_off`). What is stored stays.

EVERY START IS THE OPERATOR'S YES. By a press: `start` and `rerun`, which only the operator's route calls. Both answer a second
press with the attempt that is there, before anything is read. By the choice they made at a LEAD's launch: `start_for_run`, which
`lead/reviews.py` calls with a call it reserved against that choice. Or by the switch `auto_reviews`: the same `start_for_run`,
which `auto_reviews.py` calls once for each new pull request, inside the daily limit. That one runs on a timer, woken by hooks;
no request of a session, no restart and no read starts one. The three ways share everything after the evidence is pinned: one
capability, one launch, one store.

THE ORDER OF A START. On the request's thread: the target's own audit, the capability, the evidence (read twice and held
to the target), the reservation, the digest. A refusal there stored nothing. Then a thread of its own: the capability
again, the work once more, `send`, the client. `send` commits before the client starts, so a crash never hides a charge.

THE REPORT FIRST. It is stored whole before the first finding is tried, so findings that are off, full or unreachable
cost nothing but their `saves`. One concern's failure is its own: the rest are still tried. `retry_save` tries the
unsaved ones again from the stored report, and has no way to the reviewer. No save is retried by itself, so what a stopped
bridge left `not_tried` waits for the operator.

WHO SAYS WHAT. The reviewer's answer names tasks and evidence. The audit's id, the reviewer as observer, the session the
work is of, its turn and its revision are the bridge's own, from the stored audit. The defect's submission id is made of
the audit's and the concern's, so a save whose answer was lost is the same submission, and is answered with its receipt.

A REPEAT is a defect an earlier review of the same session already saved, in the same words about the same place and
task. It is added to that finding, whose state stays as the operator left it. Other words are another finding: the
bridge does not guess, and the operator can link the two. No report closes, reopens or changes a finding.

A LATE ANSWER matches nothing. A cancel ends the attempt in the store first and stops the client after, so what the
client still says finds an attempt that is over.

FRESHNESS reads a transcript and runs git, which can take seconds, so no list and no status asks for it, and no answer
waits for it. The end of an attempt asks, and so does the read of one report, at most once every FRESHNESS_SECONDS: the
report is served as it is stored, and a later status says what the look found. Whatever it says, the report stays one about its own revision.

AN OFFER IS ONE READING of whole transcripts and git. Those who ask for a session's while it is being read share it: a page
that gave up and asks again adds no work. A start reads for itself.

A REVIEWER IS KNOWN BY ITS LAUNCH. Its client gets a session id minted here, and `/hook` drops a payload that carries one
(`is_reviewer`): it is no session of the rack, and hears nothing a session hears.

Nothing here logs review text, and no refusal quotes what it refused.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Collection, Mapping
from concurrent.futures import Future
from contextlib import suppress
from dataclasses import dataclass, replace
from typing import Any, Protocol

from tldrack.checklists import LINEAGE
from tldrack.claude_cli import MODEL_ALIASES
from tldrack.findings import (
    FindingEvidence,
    FindingObserver,
    FindingProducer,
    FindingReceipt,
    FindingRefused,
    FindingStore,
    FindingSubmission,
)
from tldrack.review_evidence import (
    EvidenceRefused,
    PinnedEvidence,
    ReviewSources,
    check_freshness,
    clean_target,
    collect_evidence,
    resolve_target,
)
from tldrack.review_pulls import PinnedPull, PullReviews, pull_number
from tldrack.review_store import Allowed, Bind, NoReportEnd, ReportEnd, ReviewStatus, ReviewStore, ReviewWrite
from tldrack.review_wire import (
    REVIEW_AUTO_LIMIT_MAX,
    REVIEW_AUTO_LIMIT_MIN,
    REVIEW_ID_RE,
    REVIEW_REFUSALS,
    REVIEWS_AUTO_ROUTE,
    REVIEWS_CAPABILITY_ROUTE,
    REVIEWS_OFFER_ROUTE,
    REVIEWS_PAGE_DEFAULT,
    REVIEWS_PAGE_MAX,
    REVIEWS_STATUS_ROUTE,
    ReviewRefused,
)
from tldrack.reviewer import ReviewRun, ReviewSetup, review_capability, run_review
from tldrack.session_lineage import clean_lineage
from tldrack.shared_memory import MEMORY_REV_MAX, query_fields

Json = dict[str, Any]

#: How long a capability that was read is shown. With a login each reading runs the canary, and a page asks on every poll.
CAPABILITY_SECONDS = 60
#: How long a report's freshness is shown before the read of that report looks again.
FRESHNESS_SECONDS = 60
#: How many of a session's audits before this one are searched for a repeat.
REPEATS_SEARCHED = 25
#: The pauses before an attempt's end is written again, when the store could not take it: its report was paid for.
END_AGAIN_SECONDS = (1.0, 5.0, 20.0)
#: How long a stopping bridge waits for its reviewers to be gone.
STOP_SECONDS = 3.0

#: The capability's reasons (REVIEW_UNAVAILABLE_REASONS), as a refused start says them.
UNAVAILABLE = {
    "off": "Adversarial review is off: switch it on in Settings, under Features",
    "platform": "This machine has no sandbox a review can run in",
    "client_version": "The Claude client is missing, or its release was never proven for reviews: `tldrack review prove` proves it",
    "no_login": "There is no login for reviews: run `claude setup-token`, then `tldrack review login`",
    "login_refused": "The login file is not private or not whole: `tldrack review status` says why",
    "not_subscription": "The login for reviews is not a subscription's",
    "canary_failed": "The sandbox did not hold its test program",
    "plan_unknown": "There is no recent reading of the login's plan, as right after its five-hour window resets: send a message in "
    "a rack session on that Claude profile (`tldrack review status` names it), then try again. If its plan "
    'has no five-hour window at all, say so with `"five_hour_limit": false` on the profile in profiles.json and restart the bridge',
    "plan_window": "The plan is at its limit, or in overage",
}


@dataclass(frozen=True)
class RunAudit:
    """A review that a LEAD run or the bridge itself asks for, with its own evidence: a run's target can be more than one turn, and
    a new pull request's session can be gone. How `bind` and `allowed` hold it to what the operator said yes to: owned by
    `lead/reviews.py` and `auto_reviews.py`."""

    pinned: PinnedEvidence
    label: str
    model: str
    #: The most this one call may use, at list price. Never above the bridge's own limit, which is what None says.
    list_usd: float | None
    #: Asked just before it is sent: whether the work is no longer what was pinned.
    moved: Callable[[], bool]
    bind: Bind
    allowed: Allowed
    #: How full the plan may be for it, where that is less than for a press (`review_plan.py`, A CALLER THAT CAN WAIT).
    stops: Mapping[str, float] | None = None


@dataclass(frozen=True)
class _Job:
    """What an attempt's thread needs, whoever asked for it."""

    pinned: PinnedEvidence
    moved: Callable[[], bool]
    allowed: Allowed | None = None
    list_usd: float | None = None
    stops: Mapping[str, float] | None = None


class AutoDesk(Protocol):
    """What the routes ask of the automatic reviews: `auto_reviews.py` has the rest."""

    def view(self) -> Json: ...

    def set_limit(self, limit: int) -> int: ...


class _NotSent(Exception):
    """The attempt stops just before it is sent: `reason` ends it, and None is one that is over already."""

    def __init__(self, reason: str | None) -> None:
        super().__init__(reason)
        self.reason = reason


class ReviewService:
    def __init__(
        self,
        store: ReviewStore,
        sources: ReviewSources,
        setup: Callable[[], ReviewSetup],
        findings: FindingStore,
        *,
        on: Callable[[], bool],
        findings_on: Callable[[], bool],
        pulls: PullReviews | None = None,
        leaving: Callable[[], bool] = lambda: False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """`setup` is asked before each capability reading and each launch, so a client that moved is found. `on` is the switch
        of reviews, whatever a setup says of it. `findings_on` is the Shared memory switch, asked before each save. `pulls`: a
        session's pull requests, None where nobody can ask GitHub. `leaving`: whether this bridge is about to stop or restart."""
        self.store = store
        self._sources = sources
        self._pulls = pulls
        self._leaving = leaving
        self._on = on
        self._setup: Callable[[], ReviewSetup] = lambda: replace(setup(), on=on)
        self._findings = findings
        self._findings_on = findings_on
        self._clock = clock
        #: Called on an attempt's own thread once it is over, whoever asked for it, while it still counts as busy. Set once,
        #: before anything starts.
        self.ended: Callable[[], None] = lambda: None
        #: The automatic reviews' two requests, or None on a bridge that has none (`auto_reviews.py`).
        self.auto: AutoDesk | None = None
        self._lock = threading.Lock()
        #: Attempts with a thread, and what ends their client.
        self._running: dict[str, tuple[threading.Thread, threading.Event]] = {}
        #: Of those, the ones that were sent, in words.
        self._sent: dict[str, str] = {}
        self._stopping = threading.Event()
        #: Every session id a reviewer was given. Kept: a hook can arrive after its process is gone.
        self._reviewers: set[str] = set()
        self._checked: dict[str, float] = {}
        #: Held during a look at the work: many reports opened at once are looked at one by one.
        self._looking = threading.Lock()
        #: The offers being read now, by lineage.
        self._offers: dict[str, Future[Json]] = {}
        self._capability_lock = threading.Lock()
        self._capability: tuple[float, Json] | None = None

    # ── The bridge's own ──

    def recover(self) -> int:
        """Once, at the bridge's start, before any action: close what the last bridge left open, and send nothing."""
        return len(self.store.recover())

    def stop(self) -> None:
        """The bridge stops: end every attempt, and give its client a moment to be gone. A client has its own process group,
        so it would outlive the bridge."""
        with self._lock:
            self._stopping.set()
            running = dict(self._running)
        try:
            for audit_id in running:
                self.store.finish(audit_id, NoReportEnd("interrupted"))
        except sqlite3.Error:
            pass  # `recover` says it at the next start
        finally:
            for _thread, cancel in running.values():
                cancel.set()
        self.wait(STOP_SECONDS)

    def busy_reasons(self) -> list[str]:
        """What a restart of the bridge would lose (`freshness.py`, The busy seam): a review that was sent is paid for, until its
        report and its defects are stored. One that was not sent yet costs nothing."""
        with self._lock:
            return list(self._sent.values())

    def switched_off(self) -> None:
        """The operator switched reviews off: end every attempt, as a cancel does. One that starts beside this finds the
        switch off before it sends."""
        with self._lock:
            running = dict(self._running)
        for _thread, cancel in running.values():
            cancel.set()
        with suppress(sqlite3.Error):  # each client is told, and its own thread writes the end again
            for audit_id in running:
                self.store.cancel(audit_id)

    def wait(self, seconds: float) -> bool:
        """Whether every attempt's thread is done within `seconds`."""
        deadline = time.monotonic() + seconds
        with self._lock:
            threads = [thread for thread, _cancel in self._running.values()]
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        return not any(thread.is_alive() for thread in threads)

    def join(self, audit_id: str, seconds: float) -> None:
        """Wait until this attempt's thread is done, its defects saved too, or `seconds` are over."""
        with self._lock:
            running = self._running.get(audit_id)
        if running is not None:
            running[0].join(max(0.0, seconds))

    def is_on(self) -> bool:
        """The operator's switch, now."""
        return self._on()

    def is_reviewer(self, conversation: object) -> bool:
        """Whether a hook's `session_id` is one this service gave a reviewer."""
        return isinstance(conversation, str) and conversation in self._reviewers

    # ── Reads ──

    def read(self, path: str, query: str) -> Json:
        """The body of a 200 for one of the five `GET` routes. Raises ReviewRefused."""
        if path == REVIEWS_CAPABILITY_ROUTE:
            return self.capability()
        if path == REVIEWS_AUTO_ROUTE:  # also while it is off: a page says what is missing
            if self.auto is None:
                raise _unavailable("off")
            _only("the automatic reviews", _query(query), ())
            return self.auto.view()
        self._need_on()
        raw = _query(query)
        if path == REVIEWS_OFFER_ROUTE:
            return self.offer(_lineage(_only("an offer", raw, ("lineage",))["lineage"]))
        if path == REVIEWS_STATUS_ROUTE:
            return self.status(_id(_only("a status", raw, ("id",))["id"]))
        if "id" in raw:
            return self.detail(_id(_only("a read of one review", raw, ("id",))["id"]))
        page = _only("a page", raw, (), ("lineage", "limit", "before"))
        return self.history(
            _lineage(page["lineage"]) if "lineage" in page else None,
            limit=_int("limit", page.get("limit", REVIEWS_PAGE_DEFAULT), REVIEWS_PAGE_MAX),
            before=_int("before", page["before"], MEMORY_REV_MAX) if "before" in page else None,
        )

    def capability(self) -> Json:
        """Whether a review could be sent, as last read: for display, never for a launch. The switch is always read now."""
        if not self._on():
            return {"state": "unavailable", "reason": "off"}
        with self._capability_lock:
            if self._capability is not None and self._clock() - self._capability[0] < CAPABILITY_SECONDS:
                return self._capability[1]
            return self._read_capability()

    def last_reason(self) -> str | None:
        """Why nothing could be sent for a press at the last reading, or None; None too before the first. It reads nothing."""
        if not self._on():
            return "off"
        known = self._capability
        return known[1].get("reason") if known is not None else None

    def offer(self, lineage: str) -> Json:
        """What of one session can be reviewed now."""
        with self._lock:
            reading = self._offers.get(lineage)
            mine = reading is None
            if reading is None:
                reading = self._offers[lineage] = Future()
        if mine:
            self._read_offer(lineage, reading)
        try:
            return reading.result()
        except EvidenceRefused as refused:
            raise _refusal(refused, refused.offer) from None

    def _read_offer(self, lineage: str, reading: Future[Json]) -> None:
        """Read it for everyone who waits, whatever comes of it. Who asks once this is over gets a reading of their own."""
        said: Json | None = None
        fault: BaseException | None = None
        try:
            said = self._with_pulls(lineage, resolve_target(self._sources, lineage, self._latest))
        except BaseException as err:  # noqa: BLE001 — raised again by `result`, to each of them
            fault = err
        with self._lock:
            del self._offers[lineage]
        if fault is not None:
            reading.set_exception(fault)
        elif said is not None:
            reading.set_result(said)

    def _with_pulls(self, lineage: str, offer: Json) -> Json:
        """An offer of the branch and the turn, with the session's pull requests beside them."""
        return offer if self._pulls is None else {**offer, **self._pulls.offer(lineage, self._latest)}

    def status(self, audit_id: str) -> Json:
        """One audit without a word of its report: what a page polls, so it reads one row and nothing else."""
        found = self.store.status(audit_id)
        return {"review": found.wire() if found is not None else None}

    def history(self, lineage: str | None = None, *, limit: int = REVIEWS_PAGE_DEFAULT, before: int | None = None) -> Json:
        return self.store.history(lineage, limit=limit, before=before).wire()

    def detail(self, audit_id: str) -> Json:
        """One audit and its report, as they are stored. A look at its freshness that is due runs beside the answer."""
        found = self.store.detail(audit_id)
        if found.review is not None and found.review.over and self._look_due(audit_id):
            threading.Thread(target=self._look, args=(audit_id,), name=f"review-look-{audit_id}", daemon=True).start()
        return found.wire()

    # ── The operator's actions ──

    def act(self, body: object) -> Json:
        """`POST /reviews/action`, once the caller has checked the decision secret. Raises ReviewRefused."""
        action = body.get("action") if isinstance(body, dict) else None
        if action == "auto_limit" and self.auto is not None:  # also while it is off: what they may cost is said before
            asked = _only("a daily limit", body, ("action", "limit"))
            least, most = REVIEW_AUTO_LIMIT_MIN, REVIEW_AUTO_LIMIT_MAX
            return {"ok": True, "limit": self.auto.set_limit(_int("limit", asked["limit"], most, least))}
        self._need_on()
        if action == "start":
            asked = _only("a start", body, ("action", "target", "model"))
            target = clean_target(asked["target"])
            if target is None:
                raise _invalid("a start names a target exactly as it was offered")
            write = self.start(target, _model(asked["model"]))
        elif action == "rerun":
            asked = _only("a rerun", body, ("action", "id", "model"))
            write = self.rerun(_id(asked["id"]), _model(asked["model"]))
        elif action == "cancel":
            write = ReviewWrite(self.cancel(_id(_only("a cancel", body, ("action", "id"))["id"])), changed=False)
        elif action == "retry_save":
            write = ReviewWrite(self.retry_save(_id(_only("a save retry", body, ("action", "id"))["id"])), changed=False)
        else:
            raise _invalid("an action is one of start, cancel, rerun, retry_save, auto_limit")
        return {"ok": True, "started": write.changed, "review": write.review.wire()}

    def start(self, target: Mapping[str, str], model: str) -> ReviewWrite:
        """The first attempt at an offered target; the newest one when it has any."""
        there = self.store.latest(target)
        if there is not None:
            return ReviewWrite(there, changed=False)
        pinned = self._eligible(target)
        return self._launch(
            self.store.reserve(target, label=self._name_of(target["lineage"]), model=model), self._pressed(target, pinned)
        )

    def rerun(self, audit_id: str, model: str) -> ReviewWrite:
        """One more attempt at work that is still the same. Work that moved is refused with what is there now."""
        before = self._known(audit_id)
        newest = self.store.latest(before.target) or before
        if newest.id != before.id or not before.over:
            return ReviewWrite(newest, changed=False)
        pinned = self._eligible(before.target)
        return self._launch(self.store.rerun(audit_id, model=model), self._pressed(before.target, pinned))

    def unavailable(self, stops: Mapping[str, float] | None = None) -> str | None:
        """Why nothing can be sent, read now, or None: asked before a LEAD run's call is reserved and before an automatic review.
        With `stops` of the caller's own the answer is the caller's alone: a page is never told that a press has no room."""
        if not self._on():
            return "off"
        with self._capability_lock:
            capability = self._read_capability() if stops is None else review_capability(replace(self._setup(), stops=stops))
        return capability["reason"] if capability["state"] != "available" else None

    def start_for_run(self, asked: RunAudit) -> ReviewWrite:
        """The attempt of a call that a LEAD run reserved or an automatic review bound. Before it is sent, `run_review` reads the
        capability once more, as for a press, so nothing here goes round the switch, the login or the plan."""
        self._need_on()
        target = asked.pinned.packet["target"]
        write = self.store.claim(target, label=asked.label, model=asked.model, bind=asked.bind)
        return self._launch(write, _Job(asked.pinned, asked.moved, asked.allowed, asked.list_usd, asked.stops))

    def cancel(self, audit_id: str) -> ReviewStatus:
        review = self.store.cancel(audit_id).review
        with self._lock:
            running = self._running.get(audit_id)
        if running is not None:
            running[1].set()
        return review

    def retry_save(self, audit_id: str) -> ReviewStatus:
        """Every unsaved defect once more, from the stored report."""
        self._known(audit_id)
        return self._save_defects(audit_id)

    # ── Before anything is sent ──

    def _need_on(self) -> None:
        if not self._on():
            raise _unavailable("off")

    def _known(self, audit_id: str) -> ReviewStatus:
        found = self.store.status(audit_id)
        if found is None:
            raise ReviewRefused("unknown_review", "no such review")
        return found

    def _name_of(self, lineage: str) -> str:
        """The session's name now: the audit's label, once the session is gone."""
        for row in self._sources.rows():
            held = clean_lineage(row.get("lineage"))
            if held is not None and held["id"] == lineage and row.get("live", True):
                return row["session"]
        raise ReviewRefused("unknown_session", "No live session has that lineage")

    def _latest(self, target: Mapping[str, str]) -> str | None:
        newest = self.store.latest(target)
        return newest.id if newest is not None else None

    def _read_capability(self) -> Json:
        """Read now. The caller holds `_capability_lock`, so of many pages one runs the canary."""
        now = review_capability(self._setup())
        self._capability = (self._clock(), now)
        return now

    def _eligible(self, target: Mapping[str, str]) -> PinnedEvidence:
        """The evidence of a target that can be sent now, or the refusal. Nothing is stored yet."""
        with self._capability_lock:
            capability = self._read_capability()
        if capability["state"] != "available":
            raise _unavailable(capability["reason"])
        try:
            if target["scope"] != "pull_request":
                return collect_evidence(self._sources, dict(target), self._latest)
            if self._pulls is None:
                raise EvidenceRefused("stale_target", "evidence_missing", "This bridge cannot read pull requests")
            return self._pulls.collect(target)
        except EvidenceRefused as refused:
            code, offer = refused.code, refused.offer
            if REVIEW_REFUSALS[code] == 409:  # each says what there is instead
                offer = self.offer(target["lineage"]) if offer is None else self._with_pulls(target["lineage"], offer)
            raise _refusal(refused, offer) from None

    def _freshness(self, target: Mapping[str, str], digest: str | None) -> Json:
        """Whether the work is still what was reviewed, whichever module reads it."""
        if target["scope"] != "pull_request" or self._pulls is None:
            return check_freshness(self._sources, target, digest)
        return self._pulls.freshness(target)

    def _pressed(self, target: Mapping[str, str], pinned: PinnedEvidence) -> _Job:
        """The work is asked for once more before it is sent. A session that closed since moved nothing."""
        return _Job(pinned, lambda: self._freshness(target, pinned.digest)["state"] == "stale")

    def _launch(self, write: ReviewWrite, job: _Job) -> ReviewWrite:
        """Hand a new attempt to its thread. One that somebody else made meanwhile is theirs."""
        audit = write.review
        if not write.changed:
            return write
        try:
            pull = job.pinned.pull if isinstance(job.pinned, PinnedPull) else None
            named = self.store.pin(audit.id, job.pinned.digest, pull=pull)
            if not named.changed:
                return ReviewWrite(named.review, changed=True)  # made by this press, and cancelled since
            cancel = threading.Event()
            thread = threading.Thread(target=self._run, args=(audit, job, cancel), name=f"review-{audit.id}", daemon=True)
            with self._lock:
                if self._stopping.is_set():
                    return ReviewWrite(self.store.finish(audit.id, NoReportEnd("interrupted")).review, changed=True)
                self._running[audit.id] = (thread, cancel)
                thread.start()
        except BaseException:
            with self._lock:
                self._running.pop(audit.id, None)
            self.store.finish(audit.id, NoReportEnd("interrupted"))
            raise
        return ReviewWrite(named.review, changed=True)

    # ── On the attempt's own thread ──

    def _run(self, audit: ReviewStatus, job: _Job, cancel: threading.Event) -> None:
        try:
            if self._attempt(audit, job, cancel):
                self._save_defects(audit.id)
                if self._look_due(audit.id):
                    self._look(audit.id)
        except sqlite3.Error:
            pass  # what was stored stands: a defect not marked is unsaved, and an attempt left open is closed by `recover`
        finally:
            try:
                self.ended()
            finally:
                with self._lock:
                    self._running.pop(audit.id, None)
                    self._sent.pop(audit.id, None)

    def _attempt(self, audit: ReviewStatus, job: _Job, cancel: threading.Event) -> bool:
        """Run the reviewer and close the attempt, whatever happens. Whether this left a report."""

        def sending() -> None:
            if job.moved():  # the canary takes a moment
                raise _NotSent("evidence_changed")
            if not self._on():
                raise _NotSent("off")
            with self._lock:  # before it is so, for a restart asks at any moment
                self._sent[audit.id] = _in_words(audit)
            if self._leaving():  # only after the line above: owned by `update.py`, THE LAST LOOK IS ONE OF TWO
                raise _NotSent("interrupted")
            sent = self.store.send(audit.id, allowed=job.allowed) if job.allowed is not None else self.store.send(audit.id)
            if not sent.changed:
                raise _NotSent(None)

        conversation = str(uuid.uuid4())
        self._reviewers.add(conversation)
        try:
            setup = self._setup()
            if job.list_usd is not None:
                limits = replace(setup.limits, list_usd=min(setup.limits.list_usd, job.list_usd))
                setup = replace(setup, limits=limits)
            if job.stops is not None:
                setup = replace(setup, stops=job.stops)
            run = run_review(job.pinned.packet, audit.model, setup, session_id=conversation, on_sending=sending, cancel=cancel)
        except _NotSent as stopped:
            if stopped.reason is not None:
                self._end(audit.id, NoReportEnd(stopped.reason))
            return False
        except Exception:  # noqa: BLE001 — a fault of ours still ends the attempt with a reason
            self._end_without(audit.id)
            return False
        try:
            return self._end(audit.id, _end_of(run)) and run.report is not None
        except ValueError:  # an end the store refuses: say that it failed, never leave it open
            self._end_without(audit.id)
            return False

    def _end_without(self, audit_id: str) -> None:
        """No answer this bridge can use. What was sent may have been charged, so its usage stays unknown."""
        sent = self._known(audit_id).sent_at is not None
        self._end(audit_id, NoReportEnd("client_error" if sent else "interrupted"))

    def _end(self, audit_id: str, end: ReportEnd | NoReportEnd) -> bool:
        """Write how it ended, again after a pause when the store cannot be written. Whether this was the end."""
        for pause in END_AGAIN_SECONDS:
            try:
                return self.store.finish(audit_id, end).changed
            except sqlite3.Error:
                self._stopping.wait(pause)
        return self.store.finish(audit_id, end).changed

    def _look_due(self, audit_id: str) -> bool:
        """Whether nobody asked for FRESHNESS_SECONDS. Yes is said once: who hears it looks."""
        now = self._clock()
        with self._lock:
            last = self._checked.get(audit_id)
            if last is not None and now - last < FRESHNESS_SECONDS:
                return False
            self._checked[audit_id] = now
        return True

    def _look(self, audit_id: str) -> None:
        """Ask whether the work moved, and store the answer. A report is worth reading without it."""
        try:
            with self._looking:
                stored = self._known(audit_id)
                self.store.mark_freshness(audit_id, self._freshness(stored.target, stored.evidence_digest))
        except Exception:  # noqa: BLE001 — not known, so what was known stands
            return

    # ── The findings ──

    def _save_defects(self, audit_id: str) -> ReviewStatus:
        """Try each unsaved defect once. A report is stored by now, so nothing here can lose a word of it."""
        detail = self.store.detail(audit_id)
        audit, report = detail.review, detail.report
        assert audit is not None  # the caller read it, and no audit is ever removed
        if report is None or not audit.unsaved:
            return audit
        said = {concern["id"]: concern for concern in report["concerns"]}
        saved_before: dict[tuple[str, ...], str] | None = None
        for concern_id in audit.unsaved:
            concern = said[concern_id]
            if not self._findings_on():
                audit = self.store.mark_unsaved(audit_id, concern_id, "off").review
                continue
            if saved_before is None:
                saved_before = self._saved_before(audit)
            try:
                receipt = self._capture(audit, concern, report["evidence"], saved_before.get(_words(concern)))
            except FindingRefused as refused:
                audit = self.store.mark_unsaved(audit_id, concern_id, "full" if refused.code == "full" else "refused").review
            except sqlite3.Error:
                audit = self.store.mark_unsaved(audit_id, concern_id, "unreachable").review
            else:
                audit = self.store.mark_saved(audit_id, concern_id, finding=receipt.id, rev=receipt.rev).review
        return audit

    def _capture(
        self, audit: ReviewStatus, concern: Mapping[str, Any], evidence: Collection[Mapping[str, Any]], repeats: str | None
    ) -> FindingReceipt:
        """The defect's receipt. An earlier try may have landed with its answer lost, when the finding it repeats was not yet
        there or was another: then the id is taken by the same report in another place, and this asks for that one."""
        submission = finding_submission(audit.id, concern, evidence)
        producer = FindingProducer(
            FindingObserver("reviewer", audit.id, f"Reviewer ({audit.model})"),
            source_lineage=audit.target["lineage"],
            source_label=audit.label,
            turn=audit.target["turn"],
            revision=audit.target["revision"],
            pull=self.store.pull_of(audit.id),
        )
        taken = None
        for known in (repeats, None):
            try:
                return self._findings.capture(replace(submission, repeats=known), producer)
            except FindingRefused as refused:
                if refused.code != "submission_conflict":
                    raise
                taken = refused.more["id"]
        return self._findings.capture(replace(submission, repeats=taken), producer)

    def _saved_before(self, audit: ReviewStatus) -> dict[tuple[str, ...], str]:
        """What earlier reviews of this session saved: each defect's words, and the finding that holds them."""
        found: dict[tuple[str, ...], str] = {}
        page = self.store.history(audit.target["lineage"], limit=REPEATS_SEARCHED, before=audit.seq)
        for earlier in page.reviews:  # newest first, so the newest finding of the same words wins
            saved = {save["concern"]: save["finding"] for save in earlier.saves if save["state"] == "saved"}
            report = self.store.detail(earlier.id).report if saved else None
            for concern in report["concerns"] if report is not None else ():
                if concern["id"] in saved:
                    found.setdefault(_words(concern), saved[concern["id"]])
        return found


def _in_words(audit: ReviewStatus) -> str:
    number = pull_number(audit.target)
    return f"reviewing pull request #{number}" if number is not None else f"reviewing {audit.label}"


def _words(concern: Mapping[str, Any]) -> tuple[str, ...]:
    """What makes two defects one: the task, the place and the description, whatever their case and spacing."""
    return (concern["task"], *(" ".join(concern[name].split()).casefold() for name in ("location", "description")))


def _end_of(run: ReviewRun) -> ReportEnd | NoReportEnd:
    if run.report is not None and run.counts is not None:
        return ReportEnd(run.report, run.counts, run.usage)
    return NoReportEnd(run.reason or "client_error", run.usage)


def finding_submission(audit_id: str, concern: Mapping[str, Any], evidence: Collection[Mapping[str, Any]]) -> FindingSubmission:
    """What a confirmed defect is saved with: the twin of the wire's `review_finding_submission`."""
    cited = (item for item in evidence if item["id"] in concern["evidence"])
    return FindingSubmission(
        submission_id=f"{audit_id}.{concern['id']}",
        description=concern["description"],
        impact=concern["impact"],
        evidence=(
            FindingEvidence(f"{concern['location']}\n{concern['example']}"),
            *(FindingEvidence(f"Read in: {item['label']} ({item['digest']})") for item in cited),
        ),
        next_check=concern["next_check"],
    )


# ── Requests ──────────────────────────────────────────────────────────────────────────────────────────────────
# Strict, as the wire's schemas are. The message names the fields a request has, never the ones it carried.


def _invalid(message: str) -> ReviewRefused:
    return ReviewRefused("invalid", message)


def _unavailable(reason: str) -> ReviewRefused:
    return ReviewRefused("unavailable", UNAVAILABLE[reason], {"reason": reason})


def _refusal(refused: EvidenceRefused, offer: Json | None) -> ReviewRefused:
    return ReviewRefused(refused.code, str(refused), {"offer": offer} if offer is not None else None)


def _only(what: str, given: object, needs: Collection[str], may: Collection[str] = ()) -> Json:
    if not isinstance(given, dict) or not set(needs) <= set(given) <= {*needs, *may}:
        takes = " and ".join(part for part in (", ".join(needs), f"at most {', '.join(may)}" if may else "") if part)
        raise _invalid(f"{what} takes {takes}, and nothing else")
    return given


def _query(query: str) -> Json:
    try:
        return query_fields(query, ("limit", "before"))
    except ValueError:
        raise _invalid("a read names each parameter once") from None


def _matched(pattern: re.Pattern[str], value: object, message: str) -> str:
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise _invalid(message)
    return value


def _id(value: object) -> str:
    return _matched(REVIEW_ID_RE, value, "id is a review's: audit- and 12 hex digits")


def _lineage(value: object) -> str:
    return _matched(LINEAGE, value, "lineage is a session's lineage id")


def _model(value: object) -> str:
    if not isinstance(value, str) or value not in MODEL_ALIASES:
        raise _invalid(f"model is one of {', '.join(MODEL_ALIASES)}")
    return value


def _int(name: str, value: object, high: int, low: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise _invalid(f"{name} is an integer from {low} to {high}")
    return value
