"""The fix jobs' engine: it starts the next queued job while fewer than the limit are at work, and says what became of the
sessions it started.

`advance()` IS THE ONE FUNCTION THAT STARTS A JOB. It queues none: that is the operator's FIX. One thread calls it, started only
by `start_status_server` (when it looks: `session_engine.py`, see the note there). With no job that is queued or at work, or with
the switch off, it asks tmux nothing and starts nothing. No model is called here, and a pass closes no session and merges nothing:
a job that finishes by itself is `finish.py`'s, on a thread of its own.

A JOB IS STARTED ONCE, whenever the bridge stops. The claim is on disk with a lineage before the worktree plugin is asked, and
the session wears that lineage from its first moment. So the lineage alone says what became of a job that is `starting`:

- Its session is there: the job works.
- The plugin says that it is still making it: it is waited for, however long the tree takes.
- The plugin refused, or says that it failed: the job is queued again, in its old place, and says so.
- Nobody can tell (the bridge was killed in between): it is queued again once its session was missing for the grace of
  `session_engine.py`.

ONLY A SESSION THAT IS NOT THERE ENDS A JOB. One that is idle and has said nothing still works. tmux that cannot be read is not
a tmux with no sessions: then nothing is decided and nothing starts.

WHAT HOLDS A JOB is asked before the claim, and stored with it, so the page says it after a restart too. When to try again is in
memory: after RETRY_SECONDS, or at once by a new bridge. No account, or no plugin, holds every job. A repository that is not
served, or a start that failed, holds its own job alone, and the ones behind it go on.

A PROBLEM THAT IS ONLY IN A PULL REQUEST waits until that lands (`pull_waits.py`, see the note there). That is asked first, and of
every queued job, also while the most are at work: it is not their turn that these wait for. It holds its own job alone.

A PROBLEM THAT WAS DECIDED WHILE ITS JOB WAITED ends the job: it is stopped, as the operator's STOP does, and gets no session. LATER
does that too (`store.py` `is_over`). A decision on the page does it at once (`FixStore.decided`). What that missed is found here: each
pass looks, and the claim looks again in its own transaction. So a job whose start failed after LATER does not get another.

THE FIRST LINE is FIRST_LINE, the same for every job: what the job is about is never typed, and its agent asks for it. It is typed
as a LEAD's worker gets its brief (`pane_typist.py`), pinned to the job's lineage, and queued BEFORE the session is asked for. So
no session is ever there without it, and one of a start that never came goes to nobody.

CLOSE SESSIONS (`close_sessions`) is the operator's press, and the last step of a job that finished by itself. It closes the session of a job that is settled, only while it is
known to be idle, and looks again right before.

TEXT STAYS ON ITS ROUTE. A log line here has the type of an error and nothing else.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from tldrack.fixes.pull_waits import Ask, PullWaits
from tldrack.fixes.store import Claimed, FixStore, StoredJob
from tldrack.fixes.wire import FIX_UNSETTLED, fix_is_lesson
from tldrack.fixes.worktrees import Start
from tldrack.session_engine import Close, LiveSession, SessionEngine, Sessions, close_while
from tldrack.session_lineage import LESSON_STAMP

#: Before a job that was held is tried again.
RETRY_SECONDS = 60.0

FIRST_LINE = (
    "<rack-fix/> You are the agent of one fix job that the operator started. Run `tldrack fix brief` and follow what it prints."
)
#: The holds that are the rack's and not one job's.
_EVERY_JOB = ("no_account", "no_worktrees")


@dataclass(frozen=True)
class Rack:
    """What the engine asks of the bridge.

    - `sessions`: the live sessions by the lineage each wears. None: tmux could not be read.
    - `repositories`, `start` and `making`: `worktrees.py` has them.
    - `account`: AUTO's account that can start a worker now, or None.
    - `pulls`: what became of each of these pull requests (`landed.py`). It can be slow, and is asked on a thread of its own.
    - `tell`: have FIRST_LINE typed into the session of this name, once the one with this lineage can take it.
    - `untell`: drop what waits to be typed into the session of this name, whoever it was meant for.
    """

    sessions: Sessions
    repositories: Callable[[], Collection[str] | None]
    account: Callable[[], str | None]
    start: Callable[[Start], str | None]
    making: Callable[[str, str], str | None]
    tell: Callable[[str, str], object]
    untell: Callable[[str], object]
    close: Close
    pulls: Ask
    on: Callable[[], bool] = lambda: True
    changed: Callable[[], None] = lambda: None
    log: Callable[[str], None] = lambda _line: None


def session_now(session: LiveSession | None) -> str:
    """What a job's session does, in the wire's words. One whose state is unknown counts as busy, so that it is not closed."""
    if session is None or session.ended:
        return "gone"
    return {"free": "idle", "attention": "asks"}.get(session.state, "busy")


def wire_job(job: StoredJob, live: Mapping[str, LiveSession] | None) -> dict[str, Any]:
    """A job as a reply has it, by the sessions that are there now. None: they could not be read."""
    said = {name: value for name, value in job.items() if name not in ("lineage", "session")}
    if job["proof"] is None:
        del said["proof"]  # absent for a pull request, as from a bridge that takes nothing else
    lineage = job["lineage"]
    if lineage is None:
        return {**said, "session": None}
    session = live.get(lineage) if live is not None else None
    # Not there yet is not gone: nothing is known of the session of a job that is starting until it is there.
    unknown = live is None or (session is None and job["state"] == "starting")
    now = None if unknown else session_now(session)
    return {**said, "session": {"lineage": lineage, "name": session.name if session else job["session"], "now": now}}


@dataclass
class FixEngine(SessionEngine):
    NAME = "fixes"

    store: FixStore
    rack: Rack
    #: Until when each job that was held for itself is not tried again, and why it was held.
    _paused: dict[str, tuple[float, str]] = field(default_factory=dict, init=False, repr=False)
    #: The same of every job at once, or None.
    _all_paused: tuple[float, str] | None = field(default=None, init=False, repr=False)
    #: What GitHub says of the pull requests that queued jobs wait for. Its thread starts and stops with this one.
    pulls: PullWaits = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self.pulls = PullWaits(
            ask=lambda links: self.rack.pulls(links),
            moved=lambda: self.wake(),
            on=lambda: self.rack.on(),
            log=self._log,
            monotonic=self.monotonic,
        )

    def _log(self, line: str) -> None:
        self.rack.log(line)

    def start(self) -> None:
        super().start()
        self.pulls.start()

    def stop(self) -> None:
        super().stop()
        self.pulls.stop()

    # ── A pass ──

    def advance(self) -> None:
        """Settle what became of the sessions, then start every job that can start now."""
        with self._pass:
            if self._stopped.is_set() or not self.rack.on():
                return
            queued, at_work, _ = self.store.queue()
            self._open = bool(queued or at_work)  # a FIX after the read wakes the thread, which reads again
            if not self._open:
                self._paused.clear()
                self._await_only(())
                self.pulls.only(())
                return
            moved = self._settle(at_work)
            started = moved is not None and self._start_queued()
        if moved or started:
            self.rack.changed()

    def _settle(self, at_work: Sequence[StoredJob]) -> bool | None:
        """What became of the session of each job at work, and whether any job moved. None: tmux could not be read."""
        starting = [job for job in at_work if job["state"] == "starting"]
        # Before tmux is read: one that is made in between is in the listing.
        making = {job["id"]: self.rack.making(job["id"], job["repository"]) for job in starting}
        live = self.rack.sessions()
        if live is None:
            return None
        self._await_only({job["lineage"] or "" for job in starting if making[job["id"]] != "creating"})
        moved = False
        for job in at_work:
            lineage, making_it = job["lineage"] or "", making.get(job["id"])
            session = live.get(lineage)
            if session is not None:
                if job["state"] == "starting":
                    self.store.up(lineage)
                    moved = True
            elif job["state"] == "starting":
                if making_it == "error":
                    self._give_back(job["id"], job["session"] or "", lineage, "failed")
                elif making_it != "creating" and self._never_came(lineage):
                    self._give_back(job["id"], job["session"] or "", lineage, None)
                else:
                    continue
                moved = True
                continue
            if session_now(session) == "gone":
                self.store.gone(lineage)
                moved = True
        return moved

    def _start_queued(self) -> bool:
        """Start the oldest jobs that can start, and say why the others did not. Whether anything changed."""
        queued, at_work, limit = self.store.queue()
        over, pulls = self.store.outlook(queued)
        ended = bool(over) and self.store.let_go(over) > 0
        queued = [job for job in queued if job["id"] not in over]
        self.pulls.only({link for links in pulls.values() for link in links})
        free = limit - len(at_work)
        self._paused = {job["id"]: self._paused[job["id"]] for job in queued if job["id"] in self._paused}
        why: dict[str, str | None] = {}
        started, now = False, self.monotonic()  # one time for the whole pass: a pause that ends in it holds until the next
        repositories = self.rack.repositories() if free > 0 and self._waits(None, now) is None else ()
        if repositories is None:
            self._pause(None, "no_worktrees")
        for job in queued:
            if self._stopped.is_set():
                break
            waits = self.pulls.waits(pulls[job["id"]], job["held"]) if job["id"] in pulls else None
            if waits is not None:
                why[job["id"]] = waits
                continue
            held = self._waits(job["id"], now)
            if held is None and free > 0:
                held, claimed = self._try(job, repositories or ())
                started = started or claimed
                free -= claimed and held is None
            why[job["id"]] = held
        return self.store.hold(why) or started or ended

    def _try(self, job: StoredJob, repositories: Collection[str]) -> tuple[str | None, bool]:
        """Start one job that is queued. Why it is held, or None, and whether it was claimed."""
        if job["repository"] not in repositories:
            return self._pause(job["id"], "not_served"), False
        profile = self.rack.account()
        if profile is None:
            return self._pause(None, "no_account"), False
        claimed = self.store.claim(job["id"])
        if claimed is None:
            return None, False  # it was stopped or decided meanwhile, or another bridge filled the limit
        return self._start(claimed, profile), True

    def _start(self, claimed: Claimed, profile: str) -> str | None:
        """Have the session of a job made that was just claimed. The answer is why it is held, when it was given back."""
        self.rack.untell(claimed.session)  # an earlier start's line
        self.rack.tell(claimed.session, claimed.lineage)
        now = self.store.jobs([claimed.job])[claimed.job]
        if now["state"] != "starting":
            self.rack.untell(claimed.session)
            return None  # STOP came first: it gets no session
        lineage: dict[str, object] = {"id": claimed.lineage, "purpose": "fix"}
        if fix_is_lesson(now["subject"]):
            lineage[LESSON_STAMP] = True
        try:
            held = self.rack.start(Start(claimed.job, claimed.repository, profile, lineage))
        except Exception as err:  # noqa: BLE001 — whatever it was, the plugin may have been asked
            self._log(f"fixes: a session could not be started ({type(err).__name__})")
            return None  # nobody can tell: `_settle` does, by the lineage
        if held is not None:
            self._give_back(claimed.job, claimed.session, claimed.lineage, held)
        return held

    # ── A job that did not start ──

    def _give_back(self, job: str, session: str, lineage: str, held: str | None) -> None:
        self.rack.untell(session)
        self.store.lost(lineage, held)
        if held is not None:
            self._pause(None if held in _EVERY_JOB else job, held)

    def _pause(self, job: str | None, held: str) -> str:
        """Do not try this job, or with None any job, for a while."""
        until = self.monotonic() + RETRY_SECONDS
        if job is None:
            self._all_paused = (until, held)
        else:
            self._paused[job] = (until, held)
        return held

    def _waits(self, job: str | None, now: float) -> str | None:
        """Why this job, or with None any job, is not tried again yet."""
        for pause in (self._all_paused, self._paused.get(job or "")):
            if pause is not None and now < pause[0]:
                return pause[1]
        return None

    # ── The operator's CLOSE SESSIONS ──

    def close_sessions(self, ids: Sequence[str]) -> dict[str, list[str]]:
        """The jobs whose session was closed, and those whose session is open still. One that is gone is in neither."""
        jobs, live = self.store.jobs(ids), self.rack.sessions()
        said: dict[str, list[str]] = {"closed": [], "left": []}
        for job_id in ids:
            job = jobs.get(job_id)
            lineage = job["lineage"] if job is not None else None
            if job is None or lineage is None:
                continue
            session = live.get(lineage) if live is not None else None
            if session is None:
                if live is None:
                    said["left"].append(job_id)
                continue
            if job["state"] in FIX_UNSETTLED or not _idle(session):
                said["left"].append(job_id)
                continue
            status, answer = close_while(self.rack.sessions, self.rack.close, lineage, session.name, _idle)
            if status >= 400:
                said["left"].append(job_id)
            elif answer.get("killed"):
                said["closed"].append(job_id)
        return said


def _idle(session: LiveSession) -> bool:
    """Whether nothing of a session is lost with it: it is known to be idle, or only its pane is left."""
    return session_now(session) in ("idle", "gone")
