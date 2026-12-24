"""Lessons, joined: one press reads one finished run, and ends in a draft, in `none`, or in a reason the page can show.

THE WIRE is `schemas/src/lessons.ts`. Each part owns its why: the packet `evidence.py`, the call `reflector.py`, what is kept
`store.py`. This file owns the order between them and what `/lessons` answers. The guards that need the request itself (Host,
Origin, the decision secret) are `main.py` § Lessons.

OFF BY DEFAULT. `on` is the operator's switch (`features.py` `lead_lessons`), asked on every request and, through the setup,
before each launch. It is this feature's own: consent to reviews is not consent to this, though both use one login. Off, every
route refuses before the store or a login is touched. Switching it off ends what runs and what waits (`switched`). What is
stored stays.

ONLY A PRESS STARTS A CALL. No timer, hook, read or restart does, and neither does the end of a run: `lead end` knows nothing of
this package, and the runs that wait are read from the store. So a reflector that is broken, slow or missing cannot change how
a run ends.

ONE AT A TIME. A press stores its attempt and is answered at once. One thread takes the attempts in the order they were
pressed, so REFLECT ALL is one call after another, and a later run hears the lesson an earlier one drafted. The thread is
there only while it has work.

THE ORDER OF AN ATTEMPT: the switch, the friction, the packet, the capability, `sending`, the client, `settle`. A run with no
friction ends as `none` before anything is asked of a login. `sending` commits before the client starts, so a crash never
hides a charge, and an attempt that ended meanwhile is not sent.

EVERY ATTEMPT ENDS. An end the store refuses, and any fault of ours, is written as `bridge_error` with what the call used. A
store that cannot be written is tried again (END_AGAIN_SECONDS); after that the next start ends the attempt (`recover`). A
failed one is tried again only by another press.

A LATE ANSWER matches nothing: whoever stops an attempt ends it in the store too, and what the client still says finds an
attempt that is over.

THE OPERATOR IS TOLD OF A CAP ONCE. After REFLECT ALL they have walked away, and a reflection that stopped at its cap is theirs
to press again or to call too low. `tell` (the notice of `notify.py` `send_event`) is called when the thread has no more work,
so all that was pressed together is one notice with a count, and a run pressed again meanwhile counts by how it ended last. The
thread gives up its place first: a notice that is slow, off or broken holds no run back and changes no end. One that did not
arrive is not sent again, and no restart sends one: `counts` says `stopped` until the run is pressed again. A rack page on
screen does not hold it back, as it holds back an agent's: a page that is open is not a page that is read. `cap_notice` is all
it says: two numbers in fixed words, and no run's id (`notify.py` § WHAT MAY GO IN A MESSAGE).

A REFLECTOR IS KNOWN BY ITS LAUNCH, as a reviewer is: owned by `review_service.py` — see the note there.

Nothing here logs, and no refusal quotes what it refused.
"""

from __future__ import annotations

import sqlite3
import threading
import uuid
from collections import deque
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field, replace
from typing import Any, cast

from tldrack.findings import compact_json
from tldrack.lessons.compare import look
from tldrack.lessons.evidence import NoPacket, collect_run, known_that_fit
from tldrack.lessons.reflector import REFLECTOR_LIMITS, ReflectorSetup, reflect
from tldrack.lessons.store import Answered, LessonRefused, LessonStore, Unanswered
from tldrack.lessons.wire import (
    LESSON_NO_PACKET_REASONS,
    LESSONS_COMPARISON_ROUTE,
    LESSONS_COUNTS_ROUTE,
    LESSONS_FEATURE,
    DecideAction,
    DetailRead,
    KeepAction,
    LessonInvalid,
    Packet,
    PageRead,
    PreviewRead,
    ReflectAction,
    Reflection,
    RunsRead,
    check_action,
    check_wrong,
    comparison_request,
    read_request,
    run_stopped,
)
from tldrack.review_wire import digest_of

Json = dict[str, Any]

#: The pauses before an attempt's end is written again, when the store could not take it: its answer was paid for.
END_AGAIN_SECONDS = (1.0, 5.0, 20.0)
#: How long a stopping bridge waits for its reflector to be gone.
STOP_SECONDS = 3.0
OFF = (
    "LEAD lessons are off: switch on LEAD lessons on the rack's Settings page,"
    f' or POST /features {{"set": {{"{LESSONS_FEATURE}": true}}}}'
)


def cap_notice(stopped: int) -> tuple[str, str]:
    """The title and the body for `stopped` runs, one or more."""
    title = "1 reflection stopped at its cap" if stopped == 1 else f"{stopped} reflections stopped at their cap"
    return (
        title,
        f"One may use at most {REFLECTOR_LIMITS.list_usd:.2f} USD at list price. Press REFLECT under LESSONS to try again.",
    )


@dataclass(frozen=True)
class _Job:
    """One attempt that was pressed. `cancel` ends its client, or keeps it from starting."""

    run: str
    attempt: int
    repository: str
    friction: bool
    cancel: threading.Event = field(default_factory=threading.Event)


class _Over(Exception):
    """The attempt ended before it was sent: there is nothing to send, and no end to write."""


class LessonService:
    def __init__(
        self,
        store: LessonStore,
        setup: Callable[[], ReflectorSetup],
        *,
        on: Callable[[], bool],
        tell: Callable[[str, str], object],
    ) -> None:
        """`setup` is asked before each launch, so a login or a client that changed is found. `on` is the switch of lessons,
        whatever a setup says of it. `tell` sends the operator a title and a body, if they want notices."""
        self.store = store
        self._tell = tell
        self._on = on
        self._setup: Callable[[], ReflectorSetup] = lambda: replace(setup(), on=on)
        self._lock = threading.Lock()
        #: The attempts to work on, in the order they were pressed. The first is the one the thread has.
        self._jobs: deque[_Job] = deque()
        self._thread: threading.Thread | None = None
        self._stopping = threading.Event()
        #: Every session id a reflector was given. Kept: a hook can arrive after its process is gone.
        self._reflectors: set[str] = set()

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
                self.store.settle(job.run, job.attempt, Unanswered("cancelled"))

    def stop(self) -> None:
        """The bridge stops: end every attempt, and give the client a moment to be gone. It has its own process group, so it
        would outlive the bridge."""
        with self._lock:
            self._stopping.set()
        jobs = self._pending()
        try:
            for job in jobs:
                self.store.settle(job.run, job.attempt, Unanswered("interrupted"))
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

    def is_reflector(self, conversation: object) -> bool:
        """Whether a hook's `session_id` is one this service gave a reflector."""
        return isinstance(conversation, str) and conversation in self._reflectors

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
            return self.store.runs(cast(RunsRead, read))
        return self.store.page(cast(PageRead, read))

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
        return {"ok": True, "lesson": self.store.decide(cast("KeepAction | DecideAction", action))}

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

    def off(self) -> LessonRefused | None:
        """The refusal of every route while the switch is off, or None."""
        return None if self._on() else LessonRefused("off", OFF, {"feature": LESSONS_FEATURE})

    def _need_on(self) -> None:
        refused = self.off()
        if refused is not None:
            raise refused
        self.store.note_on()

    def _press(self, action: ReflectAction) -> Json:
        run, replayed = self.store.reflect(action)
        if not replayed:
            ended = self._start(_Job(run["run"], run["rev"], run["repository"], run["friction"]))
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
        return self.store.settle(job.run, job.attempt, Unanswered(reason)).reflection

    def _work(self) -> None:
        """Every attempt there is, one after another. It leaves under the lock, so no press is handed to a thread that left, and
        only then says which stopped at their cap."""
        stopped: set[str] = set()
        while True:
            with self._lock:
                if not self._jobs:
                    self._thread = None
                    break
                job = self._jobs[0]
            try:
                end = self._attempt(job)
            except _Over:
                end = None
            except Exception:  # noqa: BLE001 — a fault of ours still ends the attempt, and the next one gets its turn
                end = Unanswered("bridge_error")
            stopped.discard(job.run)
            if end is not None and run_stopped(self._settle(job, end)):
                stopped.add(job.run)
            with self._lock:
                self._jobs.popleft()
        if stopped:
            with suppress(Exception):  # whatever becomes of a notice, every attempt has its end
                self._tell(*cap_notice(len(stopped)))

    def _attempt(self, job: _Job) -> Answered | Unanswered:
        """Read one run, and say how that ended."""
        if job.cancel.is_set():
            return Unanswered(self._stopped())
        if not self._on():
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
            if not self.store.sending(job.run, job.attempt, digest_of(compact_json(packet))).changed:
                raise _Over

        conversation = str(uuid.uuid4())
        self._reflectors.add(conversation)
        ended = reflect(packet, self._setup(), session_id=conversation, on_sending=sending, cancel=job.cancel)
        if ended.answer is not None and ended.usage is not None:
            return Answered(ended.answer, packet["evidence"], ended.usage)
        reason = ended.reason or "bridge_error"
        return Unanswered(self._stopped() if reason == "cancelled" else reason, ended.usage)

    def _stopped(self) -> str:
        """Why an attempt that was told to stop did."""
        return "interrupted" if self._stopping.is_set() else "cancelled"

    def _packet(self, job: _Job) -> Packet:
        known = known_that_fit(self.store.known(job.repository))
        with self.store.db.read() as conn:
            conn.execute("BEGIN")  # one view of the run
            return collect_run(conn, self.store.run_root, job.run, known)

    def _settle(self, job: _Job, end: Answered | Unanswered) -> Reflection | None:
        """Write how it ended, and say what is stored. What the store refuses becomes `bridge_error`, with what was used when
        that can be kept. None: it cannot be written."""
        for said in (end, Unanswered("bridge_error", end.usage), Unanswered("bridge_error")):
            try:
                return self._write(job, said)
            except sqlite3.OperationalError:
                return None  # it cannot be written now: `recover` ends it at the next start
            except Exception:  # noqa: BLE001 — refused whole, so the attempt still runs: the next one says less
                continue
        return None

    def _write(self, job: _Job, end: Answered | Unanswered) -> Reflection:
        for pause in END_AGAIN_SECONDS:
            try:
                return self.store.settle(job.run, job.attempt, end).reflection
            except sqlite3.OperationalError:
                self._stopping.wait(pause)
        return self.store.settle(job.run, job.attempt, end).reflection
