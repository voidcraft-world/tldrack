"""The playbooks' engine: it starts the session of each step when the step's turn has come, and says what a step waits for.

`advance()` IS THE ONE FUNCTION THAT STARTS WORK. It takes one step at a time from the store and starts its session, until
nothing more can start. It never begins a run: that is the operator's RUN. One thread calls it, started only by
`start_status_server`: once at bridge start, at each `wake()` (RUN, a settled step), when a session ends or ends its turn while
a run is open (`session_moved`), and every TICK_SECONDS while one is. With no open run, or with the switch off, it asks tmux
nothing and starts nothing. No model is called here, nothing is typed into a pane, and a pass closes no session.

A STEP IS STARTED ONCE, whenever the bridge stops. The claim is on disk with a lineage before tmux is asked, and the session
wears that lineage from its first moment, so the lineage alone says what became of a step that is `starting`:

- Its session is there: the step runs.
- The start was refused before tmux was asked: the step is `ready` again at once.
- Nobody can tell yet (the bridge was killed, tmux timed out or failed): a tmux call that is still under way can make the
  session a moment later, so the step is given back only once its session was missing for START_GRACE_SECONDS.

tmux that cannot be read is not a tmux with no sessions: then nothing is decided and nothing starts.

A DIRECTORY IS BUSY while a step at work holds it (the store's own rule), and while the session of ANY step still works in it.
A step can be settled, or its run stopped, while its agent is in the middle of a turn: what comes next in that directory waits
for the end of that turn. A session whose state is unknown counts as working: after a restart the rack has not heard from it.

So what holds a directory is never idle, and CLOSE SESSIONS leaves it alone: the line of the held step names that session, for
the operator to look at and close.

CLOSE SESSIONS (`close_sessions`) is the operator's press, for a run that is over. It closes a session only when it wears the
lineage its step holds and is known to be idle: one at work, one that waits for an answer and one whose state is unknown are
left. Each is looked at again right before it is closed, because its name can be another session's by then, and a turn can
have begun.

WHAT IS CHECKED BEFORE THE CLAIM. A claim that is given back moves the step's rev, which makes a press on it stale. So the
directory and the account are asked for first, and a step that cannot start stays `ready`, unclaimed, with the reason in
memory. After a start that was refused all the same, the step waits RETRY_SECONDS.

`needs` IS READ, NEVER STORED, and moves no step: a turn that ended is not a step that is done. What a step asks is in memory
(`questions.py`), and each look at tmux tells it which sessions hold a step.

TEXT STAYS ON ITS ROUTE. A log line here has the type of an error and nothing else.
"""

from __future__ import annotations

import os.path
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import KW_ONLY, dataclass, field
from typing import Any, NamedTuple

from tldrack.playbooks.questions import StepQuestions
from tldrack.playbooks.store import Claimed, PlaybookStore, StoredRun, StoredStep
from tldrack.playbooks.wire import PLAYBOOK_SESSIONS_MAX, OpenRunAction, any_line
from tldrack.profiles import PROMPT_KINDS

#: How often an open run is looked at when nothing woke the engine.
TICK_SECONDS = 15.0
#: Longer than the bridge waits for tmux to make a session (main.py `SPAWN_TIMEOUT_SECONDS`).
START_GRACE_SECONDS = 30.0
#: Between two starts of a step whose first one was refused.
RETRY_SECONDS = 60.0
#: So long after its claim, a session with no turn behind it is about to begin one. After that its prompt was lost.
FIRST_TURN_SECONDS = 120

#: Every step's first prompt. The step's own words are never on a command line: its agent asks for them.
FIRST_PROMPT = (
    "You are the agent of one step of a playbook run that the operator started. "
    "Run `tldrack playbook brief` and follow what it prints."
)
#: A Codex session has no slash skills.
SKILL_KINDS = ("claude",)

HELD_DIRECTORY = "Another session is at work in this directory"
#: These two name the session, as it is called now: see A DIRECTORY IS BUSY.
HELD_LEFT_OVER = (
    "{session}, an earlier step's session, is still at work in this directory: this step starts once it stops or is closed"
)
HELD_UNKNOWN = (
    "{session}, an earlier step's session, is in this directory, and the rack cannot tell whether it still works: "
    "this step starts once it is known to have stopped, or is closed"
)
HELD_SESSIONS = f"{PLAYBOOK_SESSIONS_MAX} sessions of this playbook run are at work, the most at once"
HELD_SAVED = "Its directory is not one of the saved launch directories any more, or it is gone"
HELD_ACCOUNT = "No account can start a session right now"
HELD_CLAUDE = "No Claude account can start a session right now, and a step with skills needs one"


class LiveSession(NamedTuple):
    """A session that is there and wears a step's lineage. `state` is the rack's word for it, `prompted` that a turn is known
    to have run in it, `ended` that its job is over while its pane is still held open."""

    name: str
    state: str
    prompted: bool = False
    ended: bool = False


class Start(NamedTuple):
    """The session to start for a claimed step. `title` names it on the rack."""

    profile: str
    prompt: str
    lineage: dict[str, str]
    directory: str
    title: str


@dataclass(frozen=True)
class Rack:
    """What the engine asks of the bridge.

    - `sessions`: the live sessions that wear a playbook lineage, by its id. None: tmux could not be read.
    - `resolve`: `LaunchDirectories.resolve`.
    - `pick`: AUTO's account among these CLIs, or None when none can start a session.
    - `spawn`: a status and a body, as `POST /spawn` has them. Below 500, and 503, nothing was started.
    - `close`: close the session of this name, as `POST /kill-session` does and with its answer, if `still` says yes when
      asked right before.
    """

    sessions: Callable[[], Mapping[str, LiveSession] | None]
    resolve: Callable[[object], str]
    pick: Callable[[tuple[str, ...]], str | None]
    spawn: Callable[[Start], tuple[int, Mapping[str, Any]]]
    close: Callable[[str, Callable[[], bool]], tuple[int, Mapping[str, Any]]]
    on: Callable[[], bool] = lambda: True
    changed: Callable[[], None] = lambda: None
    log: Callable[[str], None] = lambda _line: None


class _View(NamedTuple):
    """The open runs, and each directory where a session works, by its real path, with why a step there is held."""

    runs: dict[str, StoredRun]
    busy: dict[str, str]


def _at_work(run: StoredRun) -> list[StoredStep]:
    return [step for step in run["steps"] if step["state"] in ("starting", "running")]


def _work(run: StoredRun, step_id: str) -> dict[str, Any]:
    return next(step for step in run["body"]["steps"] if step["id"] == step_id)


def held_by(line: str, session: str) -> str:
    """HELD_LEFT_OVER or HELD_UNKNOWN of this session. Its name can be anything: tmux takes a rename from any shell."""
    return any_line(line.format(session=any_line(session)[:100] or "A session"))


def _refused_line(error: object) -> str:
    """Why a start was refused, as the wire's one line: tmux's own words can hold anything."""
    return any_line(f"No session started: {any_line(str(error)) or 'no reason was given'}")


@dataclass
class PlaybookEngine:
    store: PlaybookStore
    rack: Rack
    _: KW_ONLY
    monotonic: Callable[[], float] = time.monotonic
    questions: StepQuestions = field(default_factory=StepQuestions, init=False, repr=False)
    _pass: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _wake: threading.Event = field(default_factory=threading.Event, init=False, repr=False)
    _stopped: threading.Event = field(default_factory=threading.Event, init=False, repr=False)
    _thread: threading.Thread | None = field(default=None, init=False, repr=False)
    #: Whether a run was open at the last look. True until the first one.
    _open: bool = field(default=True, init=False)
    #: Why each `ready` step is held, by run and step, as the last pass found it. Replaced whole, never edited.
    _holds: Mapping[tuple[str, str], str] = field(default_factory=dict, init=False, repr=False)
    #: A refused start: when the step may be tried again, and why it was refused.
    _refused: dict[tuple[str, str], tuple[float, str]] = field(default_factory=dict, init=False, repr=False)
    #: When the session of each `starting` step was first found missing.
    _missing: dict[str, float] = field(default_factory=dict, init=False, repr=False)

    # ── When it looks ──

    def start(self) -> None:
        if self._thread is None:
            self._wake.set()  # the first look is now
            self._thread = threading.Thread(target=self._loop, name="playbooks", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """No session is started after this but one that is being started now."""
        self._stopped.set()
        self._wake.set()

    def wake(self) -> None:
        """Look now: a run was started, or a step was settled. Safe on any thread, and it waits for nothing."""
        self._open = True
        self._wake.set()

    def session_moved(self) -> None:
        """A session ended, or its turn did. With no open run that is nothing to the engine."""
        if self._open:
            self._wake.set()

    def _loop(self) -> None:
        while not self._stopped.is_set():
            woken = self._wake.wait(TICK_SECONDS)
            self._wake.clear()
            if not (woken or self._open):
                continue
            try:
                self.advance()
            except Exception as err:  # noqa: BLE001 — one bad pass must not end the ones after it
                self.rack.log(f"playbooks: a pass failed ({type(err).__name__})")

    # ── A pass ──

    def advance(self) -> None:
        """Start every step that can start now."""
        with self._pass:
            if self._stopped.is_set() or not self.rack.on():
                return
            runs = self.store.open_runs()
            self._open = bool(runs)  # a RUN after the read wakes the thread, which reads again
            if not runs:
                self._holds = {}
                self._refused.clear()
                self._missing.clear()
                self.questions.held_by({})
                return
            before = self._holds
            moved = self._settle_starting(runs)
            holds: dict[tuple[str, str], str] = {}
            started = self._start_ready(holds)
            self._holds = holds
        if moved or started or holds != before:
            self.rack.changed()

    def _settle_starting(self, runs: list[StoredRun]) -> bool:
        """What became of each step that is `starting`: see A STEP IS STARTED ONCE."""
        waiting = [step["lineage"] for run in runs for step in run["steps"] if step["state"] == "starting" and step["lineage"]]
        self._missing = {lineage: at for lineage, at in self._missing.items() if lineage in waiting}
        live = self.rack.sessions() if waiting else None
        if live is None:
            return False
        moved = False
        for lineage in waiting:
            if lineage in live:
                self.store.up(lineage)
                moved = True
            elif self.monotonic() - self._missing.setdefault(lineage, self.monotonic()) >= START_GRACE_SECONDS:
                self.store.lost(lineage)
                moved = True
        return moved

    def _start_ready(self, holds: dict[tuple[str, str], str]) -> bool:
        """Start what can start, the oldest run first, and put why the others are held in `holds`."""
        view = self._look()
        if view is None:
            holds.update(self._holds)
            return False
        started = False
        no_account: set[tuple[str, ...]] = set()
        ready = [(run_id, step["step"]) for run_id, run in view.runs.items() for step in run["steps"] if step["state"] == "ready"]
        self._refused = {at: refused for at, refused in self._refused.items() if at in ready}
        for run_id, step_id in ready:
            run = view.runs.get(run_id)
            if run is None or self._stopped.is_set():
                continue
            work = _work(run, step_id)
            if work["kind"] != "agent":
                continue
            claimed = None
            why = self._held(run, work, view)
            if why is None:
                kinds = SKILL_KINDS if work["skills"] else PROMPT_KINDS
                profile = self.rack.pick(kinds) if kinds not in no_account else None
                if profile is None:
                    no_account.add(kinds)
                    why = HELD_CLAUDE if work["skills"] else HELD_ACCOUNT
                else:
                    claimed = self.store.claim_ready(run_id, view.busy, steps=(step_id,))
                    if claimed is not None:
                        started = True
                        why = self._start(claimed, profile, work["title"])
            if why is not None:
                holds[run_id, step_id] = why
            if claimed is not None and (view := self._look()) is None:  # a start takes a while: the rest is judged by now
                holds.update({at: why for at, why in self._holds.items() if at not in holds})
                break
        return started

    def _look(self) -> _View | None:
        """What is open and who works where. None when tmux cannot be read.

        The sessions of steps at work are in it too: a step can be settled between this look and the claim, and its
        directory is free in the store from then on, while its agent is still in the turn that settled it."""
        live = self.rack.sessions()
        if live is None:
            return None
        self.questions.held_by({session.name: lineage for lineage, session in live.items()})
        busy: dict[str, str] = {}
        for lineage, session in live.items():
            held = self.store.session_row(lineage)
            run = self.store.run(held["run"]) if held is not None else None
            if held is None or run is None:
                continue
            if self._works(session, next(step for step in run["steps"] if step["step"] == held["step"])):
                directory = os.path.realpath(_work(run, held["step"])["directory"])
                busy[directory] = held_by(HELD_UNKNOWN if session.state == "unknown" else HELD_LEFT_OVER, session.name)
        runs = {run["id"]: run for run in reversed(self.store.open_runs())}
        for run in runs.values():
            for step in _at_work(run):
                busy[os.path.realpath(_work(run, step["step"])["directory"])] = HELD_DIRECTORY
        return _View(runs, busy)

    def _works(self, session: LiveSession, step: StoredStep) -> bool:
        """Is the session of a step in the middle of its work, or about to begin it? A new session is idle for a moment."""
        if session.ended or session.state != "free":
            return not session.ended
        return not session.prompted and self.store.clock() - (step["started_at"] or 0) < FIRST_TURN_SECONDS

    def _held(self, run: StoredRun, work: Mapping[str, Any], view: _View) -> str | None:
        """Why a `ready` step cannot start, but for its account, which costs more to ask."""
        directory = os.path.realpath(work["directory"])
        if directory in view.busy:
            return view.busy[directory]
        if len(_at_work(run)) >= PLAYBOOK_SESSIONS_MAX:
            return HELD_SESSIONS
        if not self._saved(directory):
            return HELD_SAVED
        again_at, why = self._refused.get((run["id"], work["id"]), (0.0, ""))
        return why if why and self.monotonic() < again_at else None

    def _saved(self, directory: str) -> bool:
        """Is this very path a saved launch directory? One that now leads to another saved one is not."""
        try:
            return self.rack.resolve(directory) == directory
        except ValueError:
            return False

    def _start(self, claimed: Claimed, profile: str, title: str) -> str | None:
        """Start the session of a step that was just claimed. The answer is why it is held, when it was given back."""
        run = self.store.run(claimed.run)
        if run is None or run["state"] != "open":
            return None  # STOP came first: the step stays as it is, and gets no session
        if self._saved(claimed.directory):
            lineage = {"id": claimed.lineage, "purpose": "playbook"}
            try:
                status, body = self.rack.spawn(Start(profile, FIRST_PROMPT, lineage, claimed.directory, title))
            except Exception as err:  # noqa: BLE001 — whatever it was, tmux may have been asked
                self.rack.log(f"playbooks: a session could not be started ({type(err).__name__})")
                return None
            if status < 400:
                self.store.up(claimed.lineage)
                return None
            if status >= 500 and status != 503:
                return None  # nobody can tell: `_settle_starting` does, by the lineage
            why = _refused_line(body.get("error"))
        else:
            why = HELD_SAVED
        self.store.lost(claimed.lineage)
        self._refused[claimed.run, claimed.step] = (self.monotonic() + RETRY_SECONDS, why)
        return why

    # ── What is closed ──

    def close_sessions(self, action: OpenRunAction) -> tuple[list[str], list[str]] | None:
        """The operator's `close_sessions`: the steps whose session was closed, and those whose session was left. One that is
        gone is in neither. None: tmux could not be read, and nothing was closed."""
        held = self.store.sessions_left(action)
        run, live = self.store.run(action["run"]), self.rack.sessions()
        if run is None or live is None:
            return None
        closed: list[str] = []
        left: list[str] = []
        for step in run["steps"]:
            session = live.get(held.get(step["step"], ""))
            if session is None:
                continue
            status, said = (409, {}) if self._works(session, step) else self._close(session, step)
            if status >= 400:
                left.append(step["step"])
            elif said.get("killed"):
                closed.append(step["step"])
        return closed, left

    def _close(self, session: LiveSession, step: StoredStep) -> tuple[int, Mapping[str, Any]]:
        def still() -> bool:
            now = (self.rack.sessions() or {}).get(step["lineage"] or "")
            return now is not None and now.name == session.name and not self._works(now, step)

        return self.rack.close(session.name, still)

    # ── What the rack's rows say ──

    def on_rows(self, rows: Iterable[dict[str, Any]]) -> None:
        """Put `playbook` on each live row of a snapshot whose session holds a step: the ids and the two titles, and no other
        text of the run. With the switch off no row gets it. A store that cannot be read costs the key, never the snapshot."""
        if not self.rack.on():
            return
        stamped = {
            row["lineage"]["id"]: row
            for row in rows
            if row.get("live") and (row.get("lineage") or {}).get("purpose") == "playbook"
        }
        if not stamped:
            return
        try:
            held = self.store.session_rows(stamped)
        except sqlite3.Error as err:
            self.rack.log(f"playbooks: the rows of a snapshot could not be read ({type(err).__name__})")
            return
        for lineage, said in held.items():
            stamped[lineage]["playbook"] = said

    # ── What a step waits for ──

    def needs(self, run: StoredRun, step: StoredStep, live: Mapping[str, LiveSession]) -> tuple[str | None, str | None]:
        """The wire's `needs` of a step and its `line`, by `live`, the sessions that are there (`Rack.sessions`)."""
        if run["state"] != "open":
            return None, None
        if step["state"] == "ready":
            if _work(run, step["step"])["kind"] == "you":
                return "you", None
            why = self._holds.get((run["id"], step["step"]))
            return ("held", why) if why is not None else (None, None)
        if step["state"] != "running":
            return None, None
        session = live.get(step["lineage"] or "")
        if session is None:
            return "gone", None
        question = self.questions.of(step["lineage"] or "")
        if not session.ended and (question is not None or session.state == "attention"):
            return "asks", question.text if question is not None else None
        return (None if self._works(session, step) else "stopped"), None
