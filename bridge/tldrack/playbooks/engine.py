"""The playbooks' engine: it starts the session of each step when the step's turn has come, and says what a step waits for.

`advance()` IS THE ONE FUNCTION THAT STARTS WORK. It takes one step at a time from the store and starts its session, until
nothing more can start. It never begins a run: that is the operator's RUN. One thread calls it, started only by
`start_status_server`: once at bridge start, at each `wake()` (RUN, a settled step), when a session ends or ends its turn while
a run is open (`session_moved`), and every TICK_SECONDS while one is. A session that A STEP THAT IS DONE still has keeps it
looking as an open run does. With neither, or with the switch off, it asks tmux nothing and starts nothing. No model is called here, and nothing is typed into a pane.

A STEP IS STARTED ONCE, whenever the bridge stops. The claim is on disk with a lineage before tmux is asked, and the session
wears that lineage from its first moment, so the lineage alone says what became of a step that is `starting`:

- Its session is there: the step runs.
- The start was refused before tmux was asked: the step is `ready` again at once.
- Nobody can tell yet (the bridge was killed, tmux timed out or failed): a tmux call that is still under way can make the
  session a moment later, so the step is given back only once its session was missing for START_GRACE_SECONDS (session_engine.py).

tmux that cannot be read is not a tmux with no sessions: then nothing is decided and nothing starts.

A DIRECTORY IS BUSY while a step holds it or its session still works in it. Parallel runs of one playbook can share
directories while both runs are open.
A step can be settled, or its run stopped, while its agent is in the middle of a turn: what comes next in that directory waits
for the end of that turn. That can be the next round of its own loop, so a session of an earlier round counts as well. A session whose state is unknown
counts as working: after a restart the rack has not heard from it.

So what holds a directory is never idle, and CLOSE SESSIONS leaves it alone: the line of the held step names that session, for
the operator to look at and close.

CLOSE SESSIONS (`close_sessions`) is the operator's press, for a run that is over. It closes a session only when it wears the
lineage its step holds, or held in an earlier round, and is known to be idle: one at work, one that waits for an answer and one whose state is unknown are
left. Each is looked at again right before it is closed, because its name can be another session's by then, and a turn can
have begun.

A STEP THAT IS DONE GIVES ITS SESSION BACK (`_close_done`), by the rules of session_engine.py `DoneSessions`. Its result, its
caveats and its sub-steps are on the board. The switch `playbook_close` (`features.py`) turns this off. What is a step's own:

- Its step is `done`: by its agent's word or the operator's. A step that is skipped, or that stopped with no word, keeps its
  session, and so does a chat about the playbook, which holds no step.
- It is idle, by the rule of CLOSE SESSIONS.
- Its worktree has no open pull request, whose checks or review can need the agent that wrote it (merged, it goes), and nothing
  is typed in it and not sent (`Rack.holds`). Each look asks, not the last one alone: what is known of pull requests is read as
  it stands, and to ask is what has it read again, so one opened just before `done` is known by the end of the minute. One that
  was opened from a main checkout, or with no `gh`, is known to nobody here.

It looks only at steps that were done since this bridge started: of an older one nobody can tell what was typed to it. Those,
and all that is kept, are left to CLOSE SESSIONS. No worktree, branch or record goes with a session.

WHAT IS CHECKED BEFORE THE CLAIM. A claim that is given back moves the step's rev, which makes a press on it stale. So the
directory and the account are asked for first, and a step that cannot start stays `ready`, unclaimed, with the reason in
memory. After a start that was refused all the same, the step waits RETRY_SECONDS.

`needs` IS READ, NEVER STORED, and moves no step: a turn that ended is not a step that is done. What a step asks is in memory
(`questions.py`), and each look at tmux tells it which sessions hold a step.

THE BOARD IS TOLD WHEN ITS ANSWER CHANGED, and of nothing else (`Rack.board`, the `playbooks` hint of events.py). Three things
change what `GET /playbooks` says: a write to the store, which each action and verb tells of once it is committed; what this
engine holds in memory, told by `advance`; and what the sessions of a run or of a chat do, which the rows of each snapshot
show (`on_rows`). The hooks of every other session tell the board nothing. What moves by the clock alone (FIRST_TURN_SECONDS)
and the saved directories are told by nobody, so the domain is not advertised and the board's own poll never rests.

TEXT STAYS ON ITS ROUTE. A log line here has the type of an error and nothing else.
"""

from __future__ import annotations

import os.path
import sqlite3
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from functools import partial
from typing import Any, NamedTuple

from tldrack.asks import turn_state
from tldrack.playbooks.questions import StepQuestions
from tldrack.playbooks.store import Claimed, PlaybookStore, RunSession, StoredRun, StoredStep
from tldrack.playbooks.wire import PLAYBOOK_SESSIONS_MAX, ArchiveAction, OpenRunAction, any_line
from tldrack.playbooks.writers import PURPOSE as DESCRIBE_PURPOSE
from tldrack.profiles import PROMPT_KINDS
from tldrack.session_engine import Close, Done, DoneSessions, LiveSession, SessionEngine, Sessions, close_while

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
HELD_ACCOUNT = "No account can start a session in auto mode right now"
HELD_CLAUDE = "This step needs skills, and no Claude account can start a session in auto mode right now"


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
    - `closes`: may the session of a step that is done be closed? `holds`: has the
      session of this name an open pull request, or a line in its input that was not sent?
    - `changed`: the rack's rows are not what they were. `board`: `GET /playbooks` answers something else now.
    """

    sessions: Sessions
    resolve: Callable[[object], str]
    pick: Callable[[tuple[str, ...]], str | None]
    spawn: Callable[[Start], tuple[int, Mapping[str, Any]]]
    close: Close
    on: Callable[[], bool] = lambda: True
    closes: Callable[[], bool] = lambda: True
    holds: Callable[[str], bool] = lambda _session: False
    changed: Callable[[], None] = lambda: None
    board: Callable[[], None] = lambda: None
    log: Callable[[str], None] = lambda _line: None

    def tell(self) -> None:
        """A run moved: the board first, whose hint waits for no snapshot to be built."""
        self.board()
        self.changed()


class _View(NamedTuple):
    """The open runs, and each directory where a session works, by its real path, with why a step there is held."""

    runs: dict[str, StoredRun]
    busy: dict[tuple[str, str], str]

    def blocked(self, run: StoredRun) -> dict[str, str]:
        """Keep other playbooks, this run and leftovers from ended runs in the way."""
        return {
            directory: why
            for (owner, directory), why in self.busy.items()
            if owner == run["id"] or owner not in self.runs or self.runs[owner]["playbook"] != run["playbook"]
        }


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
class PlaybookEngine(SessionEngine):
    """When it looks, and what it does of a session that never came: owned by session_engine.py, see the notes there."""

    NAME = "playbooks"

    store: PlaybookStore
    rack: Rack
    questions: StepQuestions = field(default_factory=StepQuestions, init=False, repr=False)
    #: Why each `ready` step is held, by run and step, as the last pass found it. Replaced whole, never edited.
    _holds: Mapping[tuple[str, str], str] = field(default_factory=dict, init=False, repr=False)
    #: A refused start: when the step may be tried again, and why it was refused.
    _refused: dict[tuple[str, str], tuple[float, str]] = field(default_factory=dict, init=False, repr=False)

    #: When this engine began: see A STEP THAT IS DONE GIVES ITS SESSION BACK.
    _since: int = field(default=0, init=False, repr=False)
    _done: DoneSessions = field(init=False, repr=False)
    #: What the board shows of the sessions there are, as the last snapshot had it: see THE BOARD IS TOLD.
    _sessions_seen: frozenset[tuple[object, ...]] = field(default=frozenset(), init=False, repr=False)

    def __post_init__(self) -> None:
        self._since = int(self.store.clock())
        self._done = DoneSessions(self.rack.sessions, self.rack.close, self.rack.holds, self.monotonic)

    def _log(self, line: str) -> None:
        self.rack.log(line)

    # ── A pass ──

    def advance(self) -> None:
        """Start every step that can start now, and close the sessions that are done."""
        with self._pass:
            if self._stopped.is_set() or not self.rack.on():
                return
            runs = self.store.open_runs()
            left = self._close_done()
            self._open = bool(runs) or left  # a RUN after the read wakes the thread, which reads again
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
            self.rack.tell()

    def _settle_starting(self, runs: list[StoredRun]) -> bool:
        """What became of each step that is `starting`: see A STEP IS STARTED ONCE."""
        waiting = [step["lineage"] for run in runs for step in run["steps"] if step["state"] == "starting" and step["lineage"]]
        self._await_only(waiting)
        live = self.rack.sessions() if waiting else None
        if live is None:
            return False
        moved = False
        for lineage in waiting:
            if lineage in live:
                self.store.up(lineage)
                moved = True
            elif self._never_came(lineage):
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
            busy = view.blocked(run)
            why = self._held(run, work, busy)
            if why is None:
                kinds = SKILL_KINDS if work["skills"] else PROMPT_KINDS
                profile = self.rack.pick(kinds) if kinds not in no_account else None
                if profile is None:
                    no_account.add(kinds)
                    why = HELD_CLAUDE if work["skills"] else HELD_ACCOUNT
                else:
                    claimed = self.store.claim_ready(run_id, busy, steps=(step_id,))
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
        busy: dict[tuple[str, str], str] = {}
        for lineage, (run, step_id) in self._working(live).items():
            directory = os.path.realpath(_work(run, step_id)["directory"])
            session = live[lineage]
            busy[run["id"], directory] = held_by(HELD_UNKNOWN if session.state == "unknown" else HELD_LEFT_OVER, session.name)
        runs = {run["id"]: run for run in reversed(self.store.open_runs())}
        for run in runs.values():
            for step in _at_work(run):
                busy[run["id"], os.path.realpath(_work(run, step["step"])["directory"])] = HELD_DIRECTORY
        return _View(runs, busy)

    def _working(self, live: Mapping[str, LiveSession]) -> dict[str, tuple[StoredRun, str]]:
        """By lineage, the run and the step of each session that is at work for one, also of a run or a round that is over."""
        found = {}
        for lineage, held in self.store.session_rows(live).items():
            if not self._works(live[lineage], held.started_at):
                continue
            run = self.store.run(held.row["run"])
            if run is not None:
                found[lineage] = (run, held.row["step"])
        return found

    def _works(self, session: LiveSession, started_at: int | None) -> bool:
        """Is the session of a step in the middle of its work, or about to begin it? A new session is idle for a moment."""
        if session.ended or session.state != "free":
            return not session.ended
        return not session.prompted and self.store.clock() - (started_at or 0) < FIRST_TURN_SECONDS

    def _held(self, run: StoredRun, work: Mapping[str, Any], busy: Mapping[str, str]) -> str | None:
        """Why a `ready` step cannot start, but for its account, which costs more to ask."""
        directory = os.path.realpath(work["directory"])
        if directory in busy:
            return busy[directory]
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

    # ── What is deleted, and what is closed ──

    def delete(self, action: ArchiveAction) -> bool:
        """The operator's `delete`. False: tmux could not be read, so nobody knows who is at work, and nothing was deleted."""
        live = self.rack.sessions()
        if live is None:
            return False
        self.store.delete(action, self._working(live).keys())
        return True

    def close_sessions(self, action: OpenRunAction) -> tuple[list[str], list[str]] | None:
        """The operator's `close_sessions`: the steps whose session was closed, and those whose session was left. One that is
        gone is in neither. A step of a loop had one in each round, and is `left` while one of them is. None: tmux could not be
        read, and nothing was closed."""
        held = self.store.sessions_left(action)
        live = self.rack.sessions()
        if live is None:
            return None
        closed: dict[str, None] = {}  # in the order of the steps, each once
        left: dict[str, None] = {}
        for one in held:
            session = live.get(one.lineage)
            if session is None:
                continue
            status, said = (409, {}) if self._works(session, one.started_at) else self._close(session, one)
            if status >= 400:
                left[one.step] = None
            elif said.get("killed"):
                closed[one.step] = None
        return [step for step in closed if step not in left], list(left)

    def _close(self, session: LiveSession, held: RunSession) -> tuple[int, Mapping[str, Any]]:
        return close_while(
            self.rack.sessions, self.rack.close, held.lineage, session.name, lambda now: not self._works(now, held.started_at)
        )

    def _close_done(self) -> bool:
        """See A STEP THAT IS DONE GIVES ITS SESSION BACK. True while there is one to look at again."""
        steps = self.store.done_since(self._since) if self.rack.closes() else {}
        return bool(
            self._done.look(
                {
                    lineage: Done(step.ended_at, partial(self._works, started_at=step.started_at))
                    for lineage, step in steps.items()
                }
            )
        )

    # ── What the rack's rows say ──

    def on_rows(self, rows: Iterable[dict[str, Any]]) -> dict[str, int]:
        """Put `playbook` on each live row of a snapshot whose session holds a step: the ids and the two titles, and no other
        text of the run. `step_open: true` goes beside it while the run still waits for that step (`HeldRow`). And
        `playbook_group` on it and on the row of a chat about a playbook: what the rack draws them all under. With the switch
        off no row gets any of them. A store that cannot be read costs the keys, never the snapshot.

        The answer is when each session's step was `done`, for those that are: main.py makes `step_done` of it."""
        if not self.rack.on():
            return {}
        live = [row for row in rows if row.get("live") and row.get("lineage")]
        self._tell_of_sessions(live)
        stamped = {row["lineage"]["id"]: row for row in live if row["lineage"].get("purpose") == "playbook"}
        about = [(row, row["lineage"]["playbook"]) for row in live if row["lineage"].get("playbook")]
        if not stamped and not about:
            return {}
        try:
            held = self.store.session_rows(stamped)
            about += [(stamped[lineage], said.row["playbook"]) for lineage, said in held.items()]
            groups = self.store.groups((playbook for _row, playbook in about), (said.row["run"] for said in held.values()))
        except sqlite3.Error as err:
            self.rack.log(f"playbooks: the rows of a snapshot could not be read ({type(err).__name__})")
            return {}
        for lineage, said in held.items():
            stamped[lineage]["playbook"] = said.row
            if said.open:
                stamped[lineage]["step_open"] = True
        for row, playbook in about:
            if playbook in groups:
                row["playbook_group"] = groups[playbook]
        return {stamped[lineage]["session"]: said.done_at for lineage, said in held.items() if said.done_at is not None}

    def _tell_of_sessions(self, live: Iterable[Mapping[str, Any]]) -> None:
        """Tell the board when a session it shows came, went, was renamed or does something else: what `needs` and `writers.py`
        read of one. Two snapshots built side by side can tell once too often, which costs a read."""
        seen = frozenset(
            (
                stamp["id"],
                stamp.get("purpose"),
                row["session"],
                row.get("state"),
                turn_state(row),
                bool(row.get("prompted")),
                bool(row.get("exited")),
                row.get("auto_name"),
                (row.get("tasks") or {}).get("done"),
                (row.get("tasks") or {}).get("total"),
                self.questions.of(stamp["id"]),
            )
            for row in live
            if (stamp := row["lineage"]).get("purpose") in ("playbook", DESCRIBE_PURPOSE) or stamp.get("playbook")
        )
        if seen != self._sessions_seen:
            self._sessions_seen = seen
            self.rack.board()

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
        return (None if self._works(session, step["started_at"]) else "stopped"), None
