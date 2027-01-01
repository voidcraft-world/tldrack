"""Lessons, joined: one press reads one finished run or one problem, and ends in a draft, in `none`, or in a reason the page can show.

THE WIRE is `schemas/src/lessons.ts`. Each part owns its why: the packet `evidence.py` and `problem.py`, the session that reads it `session.py`,
what is kept `store.py`. This file owns the order between them and what `/lessons` answers. The guards that need the request
itself (Host, Origin, the decision secret, the pane) are `main.py` § Lessons.

OFF BY DEFAULT. `on` is the operator's switch (`features.py` `lead_lessons`), asked on every request and before each session.
Off, every route refuses before the store is touched. Switching it off ends what runs and what waits (`switched`). What is
stored stays, and so does a session that was started.

A SESSION MAY READ A RUN ITSELF (`_ask`, `tldrack lesson reflect`), which starts nothing and spends no more than that session does.
It takes its turn with the presses and answers under the same rules, and what it drafts waits for the operator as any draft
does: to keep one is never a session's. It names a run, so what it may not have is refused here: a run it led or worked in, whose
reader must have had no part in it, and a second one while it has one. Who it is, is its lineage, for a session's name is used again.

A SESSION MAY RETIRE A LESSON THAT BECAME CODE (`_retire`, `tldrack lesson retire`), and decide nothing else of one. GitHub has
to show first that the change is on the default branch of a repository the rack serves, as for a problem that a session resolves. That
the change does what the lesson asked is the session's word, so the history holds its proof and its name. What the operator decided
stands: a dropped or retired lesson is out of reach, but for one that came back. That one needs another change than those that did not
hold, and where a fix job has named one, it is that one. A wrong retirement is found as a change that did
not hold is: the next run that teaches the lesson brings it back.

ONLY A PRESS STARTS A SESSION. No timer, hook, read or restart does, and neither does the end of a run: `lead end` knows nothing
of this package, and the runs that wait are read from the store. So a reader that is broken, slow or missing cannot change how
a run ends.

A PROBLEM IS OF THE FINDINGS, which have a switch of their own (`problems_on`). Off, a problem is refused as `off` with that
switch's name, and one that waits is not read. Its press also names the repository, and only one that the rack serves
(`serves`): a lesson of any other would have no step to be given to.

ONE AT A TIME. A press stores its attempt and is answered at once. One thread takes the attempts in the order they were
pressed, so REFLECT ALL is one session after another, and a later run hears the lesson an earlier one drafted. The thread is
there only while it has work. An attempt with no `sent_at` is still in the queue, which is how the page tells the two apart. A
session that never answers holds the queue until the operator closes it: the page names it.

THE ORDER OF AN ATTEMPT: the switch, the friction, the packet, the session, `sending`, its answer, `settle`. A run with no
friction ends as `none` before any session starts. A problem was reported, so it always goes on. An attempt that ended while its session was starting is not read.

EVERY ATTEMPT ENDS. An end the store refuses, and any fault of ours, is written as `bridge_error`. A store that cannot be
written is tried again (END_AGAIN_SECONDS); after that the next start ends the attempt (`recover`). A failed one is tried
again only by another press.

A LATE ANSWER matches nothing: whoever stops an attempt ends it in the store too, and what its session still says finds an
attempt that is over.

Nothing here logs, and no refusal quotes what it refused.
"""

from __future__ import annotations

import sqlite3
import threading
from collections import deque
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

from tldrack.features import SHARED_MEMORY
from tldrack.findings import FINDING_ID_RE, compact_json
from tldrack.lessons.compare import look
from tldrack.lessons.evidence import NoPacket, collect_run, known_that_fit
from tldrack.lessons.problem import collect_problem
from tldrack.lessons.reflector import Reflection as Read
from tldrack.lessons.store import Answered, LessonRefused, LessonStore, Unanswered
from tldrack.lessons.wire import (
    LESSON_NO_PACKET_REASONS,
    LESSONS_COMPARISON_ROUTE,
    LESSONS_COUNTS_ROUTE,
    LESSONS_FEATURE,
    AnyPacket,
    AppliedAction,
    DecideAction,
    DetailRead,
    KeepAction,
    LessonInvalid,
    PageRead,
    PreviewRead,
    ProblemRead,
    ReflectAction,
    Reflection,
    ReflectProblemAction,
    Retirement,
    RunsRead,
    applied_again,
    check_action,
    check_said,
    check_wrong,
    comparison_request,
    next_state,
    read_request,
)
from tldrack.review_wire import digest_of

Json = dict[str, Any]

#: The pauses before an attempt's end is written again, when the store could not take it.
END_AGAIN_SECONDS = (1.0, 5.0, 20.0)
#: How long a stopping bridge waits for its thread.
STOP_SECONDS = 3.0
#: How long `brief` waits for the turn of a run that was asked for a moment ago.
TURN_SECONDS = 3.0
#: How long an answer that was taken waits to be stored before its session hears so.
STORED_SECONDS = 5.0
#: The waiting runs that a session is shown.
RUNS_SHOWN = 20
#: Why a lesson was not retired, in the words of `landed.py` `unproven`.
NOT_LANDED = {
    "not_served": "that change is in no repository the rack serves",
    "unproven": "GitHub did not say whether that change has landed: try again in a minute",
    "not_landed": "that change is not on the default branch: run this again once it is merged",
}
OFF = "LEAD lessons are off: the operator switches on LEAD lessons on the rack's Settings page"
PROBLEMS_OFF = (
    "Shared memory is off, and with it the problems that sessions report: the operator switches it on on the rack's Settings page"
)


class Reader(Protocol):
    """What reads a packet: `session.py` `SessionReader`, or a test's own."""

    def __call__(
        self, packet: AnyPacket, *, on_sending: Callable[[], None], cancel: threading.Event, asked_by: str | None = None
    ) -> Read:
        """Blocks until it is read. `on_sending` is called once its reader is up, and may raise: then nothing is to be read.
        `asked_by` is the lineage of a session that reads it itself; without one, a session is started."""

    def sessions(self) -> dict[str, str]:
        """The session that reads each run or problem now, by its id."""

    def reads(self, lineages: Iterable[str]) -> str | None:
        """The run or problem that a session with one of these lineages reads now."""

    def said(self, lineages: Iterable[str], body: object) -> Json:
        """What a session asks. Raises LessonRefused."""


@dataclass(frozen=True)
class _Job:
    """One attempt that was pressed, on a run or on a problem (`store.py` SUBJECT). `cancel` ends the wait for its answer, or keeps its session from starting."""

    subject: str
    attempt: int
    repository: str
    friction: bool = True
    asked_by: str | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    #: Its reader is up, or it ended before that.
    turn: threading.Event = field(default_factory=threading.Event)
    #: How it ended is stored, and the thread has left it.
    over: threading.Event = field(default_factory=threading.Event)

    @property
    def of_problem(self) -> bool:
        return FINDING_ID_RE.fullmatch(self.subject) is not None


class _Over(Exception):
    """The attempt ended before it was sent: there is nothing to send, and no end to write."""


class LessonService:
    def __init__(
        self,
        store: LessonStore,
        reader: Reader,
        *,
        on: Callable[[], bool],
        problems_on: Callable[[], bool] = lambda: False,
        serves: Callable[[str], bool] = lambda _repository: False,
        unproven: Callable[[str], str | None] = lambda _link: "unproven",
    ) -> None:
        """`unproven` asks GitHub why a change has not landed, None when it has (fixes/landed.py)."""
        self.store = store
        self._reader = reader
        self._on, self._problems_on, self._serves, self._unproven = on, problems_on, serves, unproven
        self._lock = threading.Lock()
        #: Held while a session asks for a run, so that one that asks twice at once has one.
        self._asking = threading.Lock()
        #: The attempts to work on, in the order they were pressed. The first is the one the thread has.
        self._jobs: deque[_Job] = deque()
        self._thread: threading.Thread | None = None
        self._stopping = threading.Event()

    # ── The bridge's own ──

    def recover(self) -> int:
        """Once, at the bridge's start, before any press: end what the last bridge left running, and send nothing."""
        return len(self.store.recover())

    def switched(self) -> None:
        """The switch was written, or a bridge starts with it. On: the store notes the first time. Off: every attempt ends, the
        one that runs and those that wait. One that is pressed beside this finds the switch off before it is sent."""
        if self._on():
            with suppress(sqlite3.Error):  # the next request notes it
                self.store.note_on()
            return
        jobs = self._pending()
        for job in jobs:
            job.cancel.set()
        with suppress(sqlite3.Error):  # each job is told, and the thread writes its end again
            for job in jobs:
                self.store.settle(job.subject, job.attempt, Unanswered("cancelled"))

    def stop(self) -> None:
        """The bridge stops: end every attempt. A session that reads one outlives the bridge, and is told when it answers."""
        with self._lock:
            self._stopping.set()
        jobs = self._pending()
        try:
            for job in jobs:
                self.store.settle(job.subject, job.attempt, Unanswered("interrupted"))
        except sqlite3.Error:
            pass  # `recover` says it at the next start
        finally:
            for job in jobs:
                job.cancel.set()
        self.wait(STOP_SECONDS)

    def wait(self, seconds: float) -> bool:
        """Whether every attempt is worked off within `seconds`."""
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(max(0.0, seconds))
        return thread is None or not thread.is_alive()

    # ── What the routes answer ──

    def read(self, path: str, query: str) -> Json:
        """The body of a 200 for `GET /lessons`, its counts or its comparison. Raises LessonRefused."""
        self._need_on()
        if path == LESSONS_COUNTS_ROUTE:
            if query:
                raise LessonRefused("invalid", "the counts take no parameter")
            return cast(Json, self.store.counts())
        try:
            if path == LESSONS_COMPARISON_ROUTE:
                return self._compared(comparison_request(query).get("repo"))
            read = read_request(query)
        except LessonInvalid as invalid:
            raise LessonRefused("invalid", str(invalid)) from None
        if "id" in read:
            return self.store.detail(cast(DetailRead, read))
        if "preview" in read:
            return self.store.preview(cast(PreviewRead, read))
        if "runs" in read:
            return self._runs(cast(RunsRead, read))
        if "problem" in read:
            return self._problem(cast(ProblemRead, read))
        return self.store.page(cast(PageRead, read))

    def _runs(self, read: RunsRead) -> Json:
        """The page of runs, with the session of the one that is being read."""
        page = self.store.runs(read)
        reading = self._reader.sessions()
        for run in page["runs"]:
            if run["run"] in reading and run["reflection"]["state"] == "running":
                run["session"] = reading[run["run"]]
        return page

    def _problem(self, read: ProblemRead) -> Json:
        """How the reading of a problem stands, with its session."""
        self._need_problems()
        found = self.store.problem(read)
        reading = self._reader.sessions()
        problem = found["problem"]
        if problem is not None and problem["reflection"] is not None and problem["reflection"]["state"] == "running":
            session = reading.get(problem["reflection"]["problem"])
            problem.update({"session": session} if session is not None else {})
        return found

    def _compared(self, repository: str | None) -> Json:
        """Whether lessons help in one repository: the one asked for, or the one whose step was the last to have its lessons
        chosen. THIS READ WRITES, at most twice for a repository in its whole life: what is stored, and why a read does it:
        owned by `compare.py` — see WHO STORES there. A repository that has no lesson here is no report, and stores nothing."""
        there = self.store.repositories()
        asked = repository if repository is not None else next(iter(there), None)
        report = look(self.store.db, self.store.run_root, asked) if asked is not None and asked in there else None
        return {"repositories": there, "report": report}

    def act(self, body: object) -> Json:
        """`POST /lessons/action`, once the caller has checked the decision secret. Raises LessonRefused."""
        self._need_on()
        try:
            action = check_action(body)
        except LessonInvalid as invalid:
            raise LessonRefused("invalid", str(invalid)) from None
        if action["action"] == "reflect":
            return self._press(cast(ReflectAction, action))
        if action["action"] == "reflect_problem":
            return self._press_problem(cast(ReflectProblemAction, action))
        return {"ok": True, "lesson": self.store.decide(cast("KeepAction | DecideAction | AppliedAction", action))}

    def wrong(self, said: object, worker: tuple[str, str] | None) -> Json:
        """`POST /lead/lesson`, from the run and the step of the pane that asked, or None: no worker's. The switch is asked
        first, as on every route. Raises LessonRefused."""
        self._need_on()
        if worker is None:
            raise LessonRefused("no_worker", "a wrong report comes from the pane of a worker in an open run")
        try:
            report = check_wrong(said)
        except LessonInvalid as invalid:
            raise LessonRefused("invalid", str(invalid)) from None
        return {"ok": True, **self.store.wrong(report, *worker)._asdict()}

    def said(self, lineages: Iterable[str], body: object, name: str = "") -> Json:
        """`POST /lessons/session`, from the lineage and the name of the pane that asked, or none. Raises LessonRefused."""
        self._need_on()
        try:
            verb, said = check_said(body)
        except LessonInvalid as invalid:
            raise LessonRefused("invalid", str(invalid)) from None
        if verb == "runs":
            return self._runs(RunsRead(runs="waiting", limit=RUNS_SHOWN))
        own = list(lineages)
        if verb == "reflect":
            return self._ask(cast(str, said), own)
        if verb == "retire":
            return self._retire(cast(Retirement, said), own, name)
        has = self._has(own)
        if has is not None and verb == "leave":
            has.cancel.set()
            self.store.settle(has.subject, has.attempt, Unanswered("cancelled"))
            return {"ok": True}
        if has is not None and not has.turn.wait(TURN_SECONDS):
            raise LessonRefused(
                "no_reflection", f"{has.subject} waits its turn: another one is being read. Ask again in a minute"
            )
        replied = self._reader.said(own, body)
        if has is not None and verb == "answer":
            has.over.wait(STORED_SECONDS)  # so that it can ask for the next one at once
        return replied

    def _has(self, lineages: list[str]) -> _Job | None:
        """The run that a session with one of these lineages asked for and has not given back."""
        return next((job for job in self._pending() if job.asked_by in lineages and not job.cancel.is_set()), None)

    def _ask(self, run_id: str, lineages: list[str]) -> Json:
        """A session asks to read a run itself (A SESSION MAY READ A RUN ITSELF)."""
        if not lineages:
            raise LessonRefused("no_reflection", "only a session of the rack can read a run: this pane is none")
        with self._asking:
            has = self._has(lineages)
            reads = has.subject if has is not None else self._reader.reads(lineages)
            if reads is not None and reads != run_id:
                raise LessonRefused("bad_transition", f"this session has {reads}: answer it first")
            if self.store.took_part(run_id, lineages):
                raise LessonRefused("bad_transition", "this session led that run or worked in it: another one has to read it")
            run = self.store.ended(run_id)
            pressed = self._press(ReflectAction(action="reflect", run=run_id, if_rev=run["rev"]), lineages[0])
            if pressed["replayed"] and has is None:
                raise LessonRefused("bad_transition", "another session reads that run now")
            return pressed

    def _retire(self, said: Retirement, lineages: list[str], name: str) -> Json:
        """A session says that a lesson became code (A SESSION MAY RETIRE A LESSON THAT BECAME CODE). `replayed`: it was said before."""
        if not lineages:
            raise LessonRefused("no_reflection", "only a session of the rack can retire a lesson: this pane is none")
        read = self.store.detail(DetailRead(id=said["id"]))
        lesson = read["lesson"]
        if lesson is None:
            raise LessonRefused("unknown_lesson", "there is no such lesson")
        applied, claim = lesson["applied"], lesson["claim"]
        if applied is not None and applied["link"] == said["link"] and lesson["back"] is None:
            return {"ok": True, "lesson": lesson, "replayed": True}
        if next_state(lesson["state"], "applied") is None and not applied_again(lesson, "applied"):
            raise LessonRefused("bad_transition", f"that lesson is {lesson['state']} already")
        if said["link"] in {entry["link"] for entry in read["history"] if entry.get("decision") == "applied"}:
            raise LessonRefused("bad_transition", "that lesson came back after that change: name the one that holds now")
        waits = claim is not None and lesson["back"] in (None, "applied_fix_waits")
        if waits and claim["link"] != said["link"]:
            raise LessonRefused("bad_transition", "a fix job named another change for that lesson: the operator decides")
        why = self._unproven(said["link"])
        if why is not None:
            raise LessonRefused("not_landed", NOT_LANDED[why])
        self._need_on()  # GitHub can take half a minute, and the operator may have switched it off
        action = AppliedAction(action="applied", id=said["id"], if_rev=lesson["rev"], link=said["link"], reason=said["proof"])
        return {"ok": True, "lesson": self.store.decide(action, {"lineage": lineages[0], "name": name}), "replayed": False}

    def off(self) -> LessonRefused | None:
        """The refusal of every route while the switch is off, or None."""
        return None if self._on() else LessonRefused("off", OFF, {"feature": LESSONS_FEATURE})

    def _need_on(self) -> None:
        refused = self.off()
        if refused is not None:
            raise refused
        self.store.note_on()

    def _need_problems(self) -> None:
        if not self._problems_on():
            raise LessonRefused("off", PROBLEMS_OFF, {"feature": SHARED_MEMORY})

    def _press_problem(self, action: ReflectProblemAction) -> Json:
        self._need_problems()
        if not self._serves(action["repository"]):
            raise LessonRefused("unknown_repository", "the rack serves no such repository")
        problem, replayed = self.store.reflect_problem(action)
        if not replayed:
            ended = self._start(_Job(problem["problem"], problem["rev"], action["repository"]))
            if ended is not None:
                problem["reflection"] = ended
        return {"ok": True, "problem": problem, "replayed": replayed}

    def _press(self, action: ReflectAction, asked_by: str | None = None) -> Json:
        run, replayed = self.store.reflect(action)
        if not replayed:
            ended = self._start(_Job(run["run"], run["rev"], run["repository"], run["friction"], asked_by))
            if ended is not None:
                run["reflection"] = ended
        return {"ok": True, "run": run, "replayed": replayed}

    # ── The thread ──

    def _pending(self) -> list[_Job]:
        with self._lock:
            return list(self._jobs)

    def _start(self, job: _Job) -> Reflection | None:
        """Hand a new attempt to the thread. Or end it here and say how: the bridge stops, or it can start no thread."""
        reason = "interrupted"
        with self._lock:
            if not self._stopping.is_set():
                self._jobs.append(job)
                if self._thread is not None:
                    return None
                thread = threading.Thread(target=self._work, name="lessons-reflect", daemon=True)
                try:
                    thread.start()
                except RuntimeError:
                    self._jobs.pop()
                    reason = "bridge_error"
                else:
                    self._thread = thread
                    return None
        return self.store.settle(job.subject, job.attempt, Unanswered(reason)).reflection

    def _work(self) -> None:
        """Every attempt there is, one after another. It leaves under the lock, so no press is handed to a thread that left."""
        while True:
            with self._lock:
                if not self._jobs:
                    self._thread = None
                    return
                job = self._jobs[0]
            try:
                end = self._attempt(job)
            except _Over:
                end = None
            except Exception:  # noqa: BLE001 — a fault of ours still ends the attempt, and the next one gets its turn
                end = Unanswered("bridge_error")
            if end is not None:
                self._settle(job, end)
            with self._lock:
                self._jobs.popleft()
            job.turn.set()
            job.over.set()

    def _attempt(self, job: _Job) -> Answered | Unanswered:
        """Read what it is about, and say how that ended."""
        if job.cancel.is_set():
            return Unanswered(self._stopped())
        if not self._may_read(job):
            return Unanswered("off")
        if not job.friction:
            return Unanswered("no_friction")
        try:
            packet = self._packet(job)
        except NoPacket as none:
            return Unanswered(none.reason if none.reason in LESSON_NO_PACKET_REASONS else "bridge_error")
        except LessonInvalid:
            return Unanswered("invalid_packet")

        def sending() -> None:
            if not self.store.sending(job.subject, job.attempt, digest_of(compact_json(packet))).changed:
                raise _Over
            job.turn.set()

        if job.cancel.is_set():
            return Unanswered(self._stopped())
        if not self._may_read(job):
            return Unanswered("off")
        ended = self._reader(packet, on_sending=sending, cancel=job.cancel, asked_by=job.asked_by)
        if ended.answer is not None:
            return Answered(ended.answer, packet["evidence"], ended.usage)
        reason = ended.reason or "bridge_error"
        return Unanswered(self._stopped() if reason == "cancelled" else reason, ended.usage)

    def _stopped(self) -> str:
        """Why an attempt that was told to stop did."""
        return "interrupted" if self._stopping.is_set() else "cancelled"

    def _may_read(self, job: _Job) -> bool:
        return self._on() and (not job.of_problem or self._problems_on())

    def _packet(self, job: _Job) -> AnyPacket:
        known = known_that_fit(self.store.known(job.repository))
        with self.store.db.read() as conn:
            conn.execute("BEGIN")  # one view of it
            if job.of_problem:
                return collect_problem(conn, job.subject, job.repository, known)
            return collect_run(conn, self.store.run_root, job.subject, known)

    def _settle(self, job: _Job, end: Answered | Unanswered) -> None:
        """Write how it ended. What the store refuses becomes `bridge_error`, with what was used when
        that can be kept."""
        for said in (end, Unanswered("bridge_error", end.usage), Unanswered("bridge_error")):
            try:
                self._write(job, said)
                return
            except sqlite3.OperationalError:
                return  # it cannot be written now: `recover` ends it at the next start
            except Exception:  # noqa: BLE001 — refused whole, so the attempt still runs: the next one says less
                continue

    def _write(self, job: _Job, end: Answered | Unanswered) -> None:
        for pause in END_AGAIN_SECONDS:
            try:
                self.store.settle(job.subject, job.attempt, end)
                return
            except sqlite3.OperationalError:
                self._stopping.wait(pause)
        self.store.settle(job.subject, job.attempt, end)
