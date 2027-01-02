"""What `GET /playbooks`, `GET /playbooks/skills` and `POST /playbooks/action` answer: the store with what only
this bridge can say of a run.

THE OPERATOR'S DOOR. An action is asked for the switch, then for the decision secret, and only then is its body read: RUN
starts agents that may merge and push. No session has a door here, whatever its pane says, and no CLI verb asks for one. The
guards that need the request itself (Host, Origin, the secret) are `main.py` § Playbooks.

WHAT IS ADDED TO A STORED RUN. What a step waits for, why it is held and what its session is called now come from the engine
and from one look at tmux for each reply, whatever it holds, a refusal's run included. When tmux cannot be read, a step that
has a session says nothing of it: `gone` would be a guess.

EVERY CHANGE IS TOLD TO THE BOARD once it is stored, so another page that shows it reads again (engine.py, THE BOARD IS TOLD).

A CHANGE OF A RUN IS TOLD AT ONCE. RUN, STOP, DONE, SKIP and RETRY send the snapshot event, with none of a run's text in it,
and wake the engine: it starts the first steps, those that a settled step freed, the one that is tried again, or those that
waited for a directory which a stopped run let go of. A session that is closed tells of itself, as every close does.

RETRY, CLOSE SESSIONS AND DELETE ASK WHO IS THERE. When tmux cannot be read they are refused, with no `code`: a session nobody
can see may still be at work, and a second one beside it is what RETRY, or a run after a DELETE, must never start.

SKILLS. Only a saved directory is read. RUN names the skills that its steps' directories do not have, and starts all the same.
Where they are looked for, and what is not seen: owned by `skills.py`, see the note there.

HISTORY IS READ A PAGE AT A TIME: `?runs=` the runs of a playbook that are over, `?id=` its versions with what each changed,
`?id=&rev=` one version whole, `?run=` one run whole, on the body it ran. UNDO writes an earlier version's body as a new
version, and like every edit it moves no run: an open one goes on with the body it has.

WHAT A RUN LEARNED is offered with each reply that has the run whole, and KEEP adds the lines the operator picked. UNDO of
the version `previous` names takes them back, also those that a run added by itself. Owned by `learned.py`, see the note there.

DRAFTS are listed beside the playbooks, `?draft=` is one whole, and ACCEPT, JOIN or DISCARD ends one. JOIN adds its new steps to
the run that is open, and the engine is woken for them. A session's way in is a route
of its own (`step_routes.py`), and nothing here runs one: RUN takes a playbook's id. Owned by `store.py`, see the note there.

DESCRIBE IT starts one session that writes a draft. The list names it until the draft comes: owned by `writers.py`, see the
note there. With the id of a playbook the press is ASK, and its session stays listed for as long as it is there, since the page
is where the operator talks to it. It holds no step, so the engine knows nothing of it, and nothing of the request is stored but a long description's file, once the request itself was not refused. The words of its first prompt: owned by `ask.py`, see the note there.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import cache
from typing import Any, cast

from tldrack.plan_doc import PlanError
from tldrack.playbooks.ask import describe_text
from tldrack.playbooks.engine import LiveSession, PlaybookEngine
from tldrack.playbooks.skills import Accounts, Skills, skills_of
from tldrack.playbooks.store import PlaybookRefused, StoredRun, StoredStep, run_row
from tldrack.playbooks.wire import (
    PLAYBOOKS_FEATURE,
    AcceptAction,
    ArchiveAction,
    DescribeAction,
    DetailRead,
    DiscardAction,
    DoneAction,
    DraftRead,
    JoinAction,
    KeepAction,
    ListRead,
    OpenRunAction,
    PlaybookInvalid,
    Run,
    RunAction,
    RunRead,
    RunRow,
    RunRowStep,
    RunsRead,
    RunStep,
    SaveAction,
    StepAction,
    StepSession,
    UndoAction,
    VersionRead,
    check_action,
    read_request,
    skills_request,
)

#: The live sessions by lineage, read at the first call of a reply and once at most. None: tmux could not be read.
Live = Callable[[], Mapping[str, LiveSession] | None]

NO_TMUX = "tmux did not answer, so the rack cannot tell which sessions are there: nothing was changed, press again"


class _NoTmux(Exception):
    """An action that has to know which sessions are there, and cannot."""


@dataclass(frozen=True)
class PlaybookRoutes:
    """Each answer is a status and a body. `directories` is `LaunchDirectories.view`, `accounts` the Claude ones, and
    `describe` starts a session with a first prompt in a saved directory, about a playbook or none: `main.py`
    `start_asked_session`. `writers` are those sessions (`writers.py`)."""

    engine: PlaybookEngine
    directories: Callable[[], Mapping[str, Any]]
    accounts: Callable[[], Accounts]
    describe: Callable[[str, str, str | None], tuple[int, dict[str, Any]]]
    writers: Callable[[], list[dict[str, Any]]] = list

    def refusal(self, not_operator: str | None = None) -> PlaybookRefused | None:
        """Why a request is refused before it is read: the switch is off, or `not_operator`, why it is not the operator's."""
        if not self.engine.rack.on():
            said = "playbooks are off: the operator switches on Playbooks on the rack's Settings page"
            return PlaybookRefused("off", said, {"feature": PLAYBOOKS_FEATURE})
        return PlaybookRefused("not_operator", not_operator) if not_operator is not None else None

    def read(self, query: str) -> tuple[int, dict[str, Any]]:
        """`GET /playbooks`, from its query string. An id that is not there is null."""
        return self._answer(lambda live: self._read(query, live))

    def skills(self, query: str) -> tuple[int, dict[str, Any]]:
        """`GET /playbooks/skills`, from its query string."""
        return self._answer(lambda _live: self._skills(query))

    def act(self, body: object) -> tuple[int, dict[str, Any]]:
        """`POST /playbooks/action`, once the caller has asked `refusal`."""
        return self._answer(lambda live: {"ok": True, **self._act(body, live)})

    def _answer(self, answer: Callable[[Live], dict[str, Any]]) -> tuple[int, dict[str, Any]]:
        live = cache(self.engine.rack.sessions)
        try:
            refused = self.refusal()
            if refused is not None:
                raise refused
            return 200, answer(live)
        except PlaybookInvalid as invalid:
            return self._refused(PlaybookRefused("invalid", str(invalid)), live)
        except PlaybookRefused as refused:
            return self._refused(refused, live)
        except _NoTmux:
            return 503, {"ok": False, "error": NO_TMUX}
        except sqlite3.Error:
            # No `code`: nobody knows whether it landed, so the page rereads. A RUN sent again gets the run that is open.
            return 500, {"ok": False, "error": "the playbook store cannot be used right now"}

    def _refused(self, refused: PlaybookRefused, live: Live) -> tuple[int, dict[str, Any]]:
        reply = refused.reply()
        return refused.status, {**reply, "run": self._run(reply["run"], live)} if "run" in reply else reply

    # ── Reads ──

    def _read(self, query: str, live: Live) -> dict[str, Any]:
        read, store = read_request(query), self.engine.store
        if "run" in read:
            run = store.run(cast(RunRead, read)["run"])
            return {"run": self._run(run, live) if run is not None else None}
        if "runs" in read:
            return store.past_runs(cast(RunsRead, read))
        if "draft" in read:
            return {"draft": store.draft(cast(DraftRead, read)["draft"])}
        if "id" in read:
            return store.version(cast(VersionRead, read)) if "rev" in read else store.detail(cast(DetailRead, read))
        listed = store.listing(cast(ListRead, read))
        runs = [self._row(run, live) for run in listed["runs"]]
        return {**listed, "runs": runs, "writers": self.writers(), "directories": self._saved()}

    def saved_directories(self) -> list[str]:
        """The paths a step may work in."""
        return [row["path"] for row in self._saved()]

    def _saved(self) -> list[dict[str, str]]:
        """The saved launch directories. A file that cannot be read has none to run in, and Settings says what is wrong."""
        try:
            return [{"path": row["path"], "label": row["label"]} for row in self.directories()["directories"]]
        except ValueError:
            return []

    def _skills(self, query: str) -> dict[str, Any]:
        directory = skills_request(query)["directory"]
        there = self._skills_in({directory})
        if directory not in there:
            raise PlaybookRefused("unknown_directory", "not a saved launch directory")
        return {"directory": directory, "skills": there[directory].rows}

    def _skills_in(self, directories: set[str]) -> dict[str, Skills]:
        """What each of them has. One that is not a saved launch directory is not read, and is not in the answer."""
        saved = self.saved_directories()
        real = {os.path.realpath(path) for path in saved}
        accounts = self.accounts()
        return {one: skills_of(one, accounts, saved) for one in directories if os.path.realpath(one) in real}

    def _missing(self, run: StoredRun) -> list[dict[str, str]]:
        """The skills that steps name and their directories do not have."""
        named = [step for step in run["body"]["steps"] if step["kind"] == "agent" and step["skills"]]
        there = self._skills_in({step["directory"] for step in named}) if named else {}
        return [
            {"step": step["id"], "skill": skill}
            for step in named
            for skill in step["skills"]
            if step["directory"] in there and skill not in there[step["directory"]].names
        ]

    # ── Actions ──

    def _act(self, body: object, live: Live) -> dict[str, Any]:
        action, store = check_action(body), self.engine.store
        said = action["action"]
        if said == "save":
            return self._edited({"playbook": store.save(cast(SaveAction, action))})
        if said == "archive":
            return self._edited({"playbook": store.archive(cast(ArchiveAction, action))})
        if said == "delete":
            if not self.engine.delete(cast(ArchiveAction, action)):
                raise _NoTmux
            self.engine.rack.tell()
            return {}
        if said == "undo":
            return self._edited({"playbook": store.undo(cast(UndoAction, action))})
        if said == "keep":
            return self._edited({"playbook": store.keep(cast(KeepAction, action))})
        if said == "accept":
            return self._edited({"playbook": store.accept(cast(AcceptAction, action))})
        if said == "join":
            grown = store.join(cast(JoinAction, action), self.saved_directories())
            self._moved()
            return {"run": self._run(grown, live)}
        if said == "discard":
            store.discard(cast(DiscardAction, action))
            return self._edited({})
        if said == "run":
            run, replayed = store.start_run(cast(RunAction, action), self.saved_directories())
            self._moved()
            return {"run": self._run(run, live), "replayed": replayed, "missing": self._missing(run)}
        if said in ("stop", "done", "skip", "retry"):
            if said == "stop":
                moved = store.stop(cast(OpenRunAction, action))
            elif said == "retry":
                moved = store.retry(cast(StepAction, action), self._there(live))
            else:
                moved = store.settle(cast(DoneAction | StepAction, action))
            self._moved()
            return {"run": self._run(moved, live)}
        if said == "close_sessions":
            sorted_out = self.engine.close_sessions(cast(OpenRunAction, action))
            if sorted_out is None:
                raise _NoTmux
            return {"closed": sorted_out[0], "left": sorted_out[1]}
        return self._describe(cast(DescribeAction, action))

    def _describe(self, action: DescribeAction) -> dict[str, Any]:
        """Start the session that writes a draft. Every refusal is of a session that did not start."""
        playbook, directory = action.get("id"), action["directory"]
        if playbook is not None:
            self.engine.store.changeable(playbook, action["if_rev"])
        if os.path.realpath(directory) not in {os.path.realpath(path) for path in self.saved_directories()}:
            raise PlaybookRefused("unknown_directory", "not a saved launch directory")
        try:
            text = describe_text(action["about"], playbook)
        except PlanError as err:
            raise PlaybookRefused("cannot_start", str(err)) from err
        status, started = self.describe(text, directory, playbook)
        if status >= 400:
            raise PlaybookRefused("cannot_start", str(started.get("error") or "no session started"))
        return {"session": started["session"], "directory": directory}

    @staticmethod
    def _there(live: Live) -> Mapping[str, LiveSession]:
        there = live()
        if there is None:
            raise _NoTmux
        return there

    def _moved(self) -> None:
        self.engine.wake()
        self.engine.rack.tell()

    def _edited(self, said: dict[str, Any]) -> dict[str, Any]:
        """A playbook or a draft was changed, which is `said` and no run's business."""
        self.engine.rack.board()
        return said

    # ── A run, as the wire has it ──

    def _run(self, run: StoredRun, live: Live) -> Run:
        steps = [self._step(run, step, live) for step in run["steps"]]
        return cast(Run, {**run, "steps": steps, "learned": self.engine.store.learned(run)})

    def _step(self, run: StoredRun, step: StoredStep, live: Live) -> RunStep:
        needs, line = self._needs(run, step, live)
        session = None
        there = None
        if step["lineage"] is not None:
            there = (live() or {}).get(step["lineage"])
            session = StepSession(lineage=step["lineage"], name=there.name if there is not None else None)
        stored = {name: value for name, value in step.items() if name != "lineage"}
        # Observed counts stay on this read. A client can complete its list without delivering the step.
        if run["ended_at"] is None and step["state"] == "running" and there and not there.ended and there.tasks:
            done, total = there.tasks
            stored["observed_tasks"] = {"done": done, "total": total}
        return cast(RunStep, {**stored, "needs": needs, "line": line, "session": session})

    def _row(self, run: StoredRun, live: Live) -> RunRow:
        row = run_row(run)
        steps = zip(row["steps"], run["steps"], strict=True)
        return {**row, "steps": [RunRowStep(**{**one, "needs": self._needs(run, step, live)[0]}) for one, step in steps]}

    def _needs(self, run: StoredRun, step: StoredStep, live: Live) -> tuple[str | None, str | None]:
        there = live() if step["lineage"] is not None else {}
        return self.engine.needs(run, step, there) if there is not None else (None, None)
