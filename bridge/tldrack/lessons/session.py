"""A reflection read by a rack session: REFLECT, or MAKE A LESSON on a problem, starts an agent in a pane, and the lesson it
answers with is checked here. The two differ in what the agent is told, and in nothing else.

THE OPERATOR CAN SEE IT, ASK IT AND STOP IT. It is a session like any other: on AUTO's account, with the operator's own login
and settings, in the repository its lesson is for. Nothing caps what it uses but the account's plan, and closing it ends the attempt. That is
what it has over the sandboxed call of `reflector.py`, which needs a login of its own, a proven client and a recent reading of
the plan, and which nobody can watch. The backtest still drafts with that call, because it compares many runs unwatched.

WHAT IT GIVES UP IS THE SANDBOX. The record quotes agents, tools and people, and this reader has tools. So its brief says that
the record is data, as `reflector.py` does, but that is a sentence and not a lock. What holds is what an answer can become: it
passes the same check as any other (`validate_answer`), and a draft reaches nobody until the operator keeps it.

WHO ANSWERS IS THE PANE. The session is started with a lineage made here, and only the session that wears it is told where the
record is or may answer. A request names no run and no problem. The first prompt is one fixed line, because other programs can read a command
line, and the agent asks for the rest (`tldrack lesson brief`).

THE RECORD IS A FILE, because it can be larger than what an agent's shell shows. Only this account can read it, and it is gone
once the attempt is over. An answer is held to the packet in memory, so an edit of the file changes nothing.

AN ANSWER THAT IS REFUSED ENDS NOTHING: the agent hears which rule it broke and sends another. The first one that holds is the
one, and another that comes after it is refused, so no session is told that an answer was taken when it was not. The attempt
also ends when its session is gone or its CLI has exited, and when it is cancelled. A cancelled session is left open. One whose
answer was taken has nothing left to do, and the rack closes it: owned by `closer.py` — see the note there.

A SESSION THAT ASKED IS NOT OURS. `tldrack lesson reflect` has a session that is there already read a run (`service.py`): then
nothing is started, and the rack is never told that it answered, so nobody closes it. It has other work and may forget this, so
it has ASKED_SECONDS, and `leave` gives the run back.

IT BLOCKS ITS CALLER, which is the one thread of `service.py`: so they are read one at a time, and a bridge that restarts ends
the attempt as `interrupted`. What its session still says then finds an attempt that is over.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tldrack.lessons.reflector import PROBLEM_INSTRUCTION, REFLECTOR_SCHEMA, SESSION_INSTRUCTION, Reflection, validate_answer
from tldrack.lessons.store import LessonRefused
from tldrack.lessons.wire import Answer, AnyPacket, LessonInvalid, check_any_packet, check_said, subject_of
from tldrack.sandboxed_call import AnswerRefused
from tldrack.session_lineage import LESSON_STAMP

#: How often the attempt looks whether its session is still there.
LOOK_SECONDS = 1.0
#: A session is gone once it was missing for this many looks in a row: one listing can miss it.
MISSING_LOOKS = 3
#: How long a session that asked for a run may keep it, and with it the queue.
ASKED_SECONDS = 30 * 60.0
FIRST_PROMPT = (
    "You read one finished LEAD run for what it teaches the next worker. The operator started you with REFLECT. "
    "Run `tldrack lesson brief` and follow what it prints."
)
PROBLEM_PROMPT = (
    "You read the reports of one problem for what it teaches the next worker. The operator started you with MAKE A LESSON. "
    "Run `tldrack lesson brief` and follow what it prints."
)
TITLE = "reflection"
OVER = (
    "no reflection waits for this session: it was answered, cancelled, or ended when the bridge restarted. There is nothing to do"
)


@dataclass(frozen=True)
class Rack:
    """What a reflection asks of the bridge.

    - `start`: a session with this first prompt and lineage, in the repository of this key: a status and a body, as
      `POST /spawn` has them. From 400 on, nothing was started.
    - `live`: the names of the live sessions, by the id of their lineage. None: tmux could not be read.
    - `answered`: the answer of the session with this lineage was taken, so it can go.
    """

    start: Callable[[str, Mapping[str, object], str], tuple[int, Mapping[str, Any]]]
    live: Callable[[], Mapping[str, str] | None]
    answered: Callable[[str], None]


@dataclass(frozen=True)
class _Open:
    packet: AnyPacket
    path: Path
    #: The session was there before and asked for this one (A SESSION THAT ASKED IS NOT OURS).
    asked: bool = False
    over: threading.Event = field(default_factory=threading.Event)
    answers: list[Answer] = field(default_factory=list)


class SessionReader:
    """`service.py` calls it with a packet and gets a `Reflection`. `reads` and `said` are about the session's own."""

    def __init__(
        self, rack: Rack, folder: Path, look_seconds: float = LOOK_SECONDS, asked_seconds: float = ASKED_SECONDS
    ) -> None:
        self._rack, self._folder, self._look_seconds, self._asked_seconds = rack, folder, look_seconds, asked_seconds
        self._lock = threading.Lock()
        self._open: dict[str, _Open] = {}

    def __call__(
        self, packet: AnyPacket, *, on_sending: Callable[[], None], cancel: threading.Event, asked_by: str | None = None
    ) -> Reflection:
        try:
            check_any_packet(packet)
        except LessonInvalid:
            return Reflection("invalid_packet", sent=False)
        lineage = asked_by or str(uuid.uuid4())
        opened = _Open(packet, self._folder / f"{subject_of(packet)}-{uuid.uuid4()}.json", asked=asked_by is not None)
        self._write(opened)
        with self._lock:
            self._open[lineage] = opened
        try:
            if not opened.asked:
                status, _body = self._rack.start(
                    PROBLEM_PROMPT if "problem" in packet else FIRST_PROMPT,
                    {"id": lineage, LESSON_STAMP: True},
                    packet["repository"],
                )
                if status >= 400:
                    return Reflection("no_session", sent=False)
            on_sending()
            reason = self._wait(lineage, opened, cancel)
            with self._lock:  # an answer that was taken counts, whatever happened beside it
                answer = opened.answers[0] if opened.answers else None
                self._open.pop(lineage)
            if answer is not None and not opened.asked:
                self._rack.answered(lineage)
            return Reflection(None if answer else reason, sent=True, answer=answer)
        finally:
            with self._lock:
                self._open.pop(lineage, None)
            opened.path.unlink(missing_ok=True)

    def _write(self, opened: _Open) -> None:
        self._folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        for left in self._folder.glob("*.json"):  # one is read at a time, so this is of a bridge that was killed
            left.unlink(missing_ok=True)
        with open(os.open(opened.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf-8") as file:
            json.dump(opened.packet, file, ensure_ascii=False, indent=1)

    def _wait(self, lineage: str, opened: _Open, cancel: threading.Event) -> str | None:
        missing, looked = 0, time.monotonic()
        ends = looked + self._asked_seconds if opened.asked else None
        while not opened.over.wait(min(0.1, self._look_seconds)):
            if cancel.is_set():
                return "cancelled"
            if ends is not None and time.monotonic() >= ends:
                return "timeout"
            if time.monotonic() - looked < self._look_seconds:
                continue
            looked = time.monotonic()
            live = self._rack.live()
            if live is not None:
                missing = 0 if lineage in live else missing + 1
            if missing >= MISSING_LOOKS:
                return "session_closed"
        return None

    # ── What the page sees ──

    def sessions(self) -> dict[str, str]:
        """The session that reads each run or problem now, by its id. One whose name cannot be told is left out."""
        with self._lock:
            reading = {lineage: subject_of(opened.packet) for lineage, opened in self._open.items()}
        live = (self._rack.live() or {}) if reading else {}
        return {subject: live[lineage] for lineage, subject in reading.items() if lineage in live}

    # ── What its session asks ──

    def reads(self, lineages: Iterable[str]) -> str | None:
        """The run or problem that a session with one of these lineages reads now."""
        with self._lock:
            return next((subject_of(self._open[lineage].packet) for lineage in lineages if lineage in self._open), None)

    def said(self, lineages: Iterable[str], body: object) -> dict[str, Any]:
        """`POST /lessons/session`, from the session with one of these lineages: none, or its own. Raises LessonRefused."""
        with self._lock:
            opened = next((self._open[lineage] for lineage in lineages if lineage in self._open), None)
        if opened is None:
            raise LessonRefused("no_reflection", OVER)
        try:
            verb, said = check_said(body)
        except LessonInvalid as invalid:
            raise LessonRefused("invalid", str(invalid)) from None
        if verb == "brief":
            return {"ok": True, "text": brief_text(opened.packet, opened.path, stays=opened.asked)}
        if verb != "answer":
            raise LessonRefused("bad_transition", f"this session reads {subject_of(opened.packet)}: answer that first")
        try:
            answer = validate_answer(opened.packet, said)
        except AnswerRefused as refused:
            raise LessonRefused("invalid", str(refused)) from None
        with self._lock:
            taken = opened.answers[0] if opened.answers else answer
            if taken != answer or not any(opened is one for one in self._open.values()):
                raise LessonRefused("no_reflection", OVER)
            opened.answers[:] = [taken]
        opened.over.set()
        return {"ok": True}


def brief_text(packet: AnyPacket, path: Path, *, stays: bool) -> str:
    """All that the session is told. Nothing in it is a word of the record. `stays`: the rack does not close it afterwards."""
    asked, kind = (PROBLEM_INSTRUCTION, "problem") if "problem" in packet else (SESSION_INSTRUCTION, "run")
    schema = json.dumps(REFLECTOR_SCHEMA, ensure_ascii=False)
    then = (
        "Once it is taken, go on with what the operator asked of you. `tldrack lesson leave` gives the run back unread. A "
        if stays
        else "Once it is taken, say in one or two sentences what you answered, and stop. Ask the operator "
        "nothing: the rack closes this session a minute later, and a "
    )
    return (
        f"{asked}\n\n"
        f"The record of {kind} {subject_of(packet)} is the JSON file '{path}'. Read all of it, in parts if it is long.\n\n"
        f"The answer is one JSON object that holds to this schema:\n{schema}\n\n"
        "Write it to a file in a temporary folder and send it with `tldrack lesson answer <file>`. If it is refused, fix the rule "
        f"it names and send it again. {then}lesson waits as a draft under LESSONS on the findings page."
    )
