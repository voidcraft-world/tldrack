"""What the agents of playbook steps ask right now: the text behind a step's `asks`, in memory alone.

TWO WAYS IN. A question dialog of Claude Code (`AskUserQuestion`) is seen by `/hook` before it opens: its first question is
kept, and the dialog runs unchanged. A question in prose is said with `tldrack playbook ask`, by the agent of any CLI. The
answer is given in the session itself. Nothing here types one.

WHEN IT IS OVER. A main-thread hook that says the session works again ends both: it was answered, or its agent went on
without an answer. A dialog also ends with its turn, because Esc closes it. A question in prose does not: ending the turn is
how its agent waits. Two hooks can say `busy` and still answer nothing: the end of the very tool call that asked (Codex
relays it), and a `Stop` that the bridge itself answers with one more thing to do (`pr_ask.py`).

ANY SESSION'S HOOK COMES HERE, so for one that holds no step this is one dictionary lookup. Who holds a step is what the
engine's last look at tmux said, moved along by a rename. A question belongs to the step's lineage, never to a name, so
a name that is used again shows nothing of the one before.

AFTER A RESTART the text is gone. A step whose session waits at a dialog reads `asks` again by the session's state; one that
asked in prose reads `stopped`, and either way it is the operator's turn.

THE TEXT goes to `GET /playbooks` and nowhere else: never in a log, an event, the snapshot or a phone push.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from tldrack.decisions import ANSWER_HOOK
from tldrack.playbooks.wire import any_line

#: These answer no question in prose, whatever state they leave the session in: see WHEN IT IS OVER.
NO_ANSWER = frozenset({"PostToolUse", "Stop"})


class Question(NamedTuple):
    """`text` is None when a dialog came with no question that can be read."""

    text: str | None
    dialog: bool


def _first_question(payload: Mapping[str, Any]) -> str | None:
    asked = payload.get("tool_input")
    questions = asked.get("questions") if isinstance(asked, dict) else None
    first = questions[0] if isinstance(questions, list) and questions else None
    text = first.get("question") if isinstance(first, dict) else None
    return any_line(text) or None if isinstance(text, str) else None


def _over(question: Question, event: str, state: str) -> bool:
    if event == "SessionEnd":
        return True
    if question.dialog:
        return state != "attention"
    return state == "busy" and event not in NO_ANSWER


@dataclass
class StepQuestions:
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    #: The lineage of each live session that holds a step, by the session's name.
    _holders: dict[str, str] = field(default_factory=dict, init=False, repr=False)
    #: By lineage. No text in a repr.
    _asked: dict[str, Question] = field(default_factory=dict, init=False, repr=False)

    def held_by(self, holders: Mapping[str, str]) -> None:
        """Who holds a step now: lineages by session name. The question of a session that is gone goes with it."""
        with self._lock:
            self._holders = dict(holders)
            there = set(holders.values())
            self._asked = {lineage: question for lineage, question in self._asked.items() if lineage in there}

    def renamed(self, old: str, new: str) -> None:
        with self._lock:
            lineage = self._holders.pop(old, None)
            self._holders.pop(new, None)  # whoever had that name is gone
            if lineage is not None:
                self._holders[new] = lineage

    def said(self, session: str, lineage: str, text: str) -> None:
        """The step's agent asked this in prose. The session is a holder from here on, or no hook of it could end this."""
        with self._lock:
            self._holders[session] = lineage
            self._asked[lineage] = Question(text, dialog=False)

    def heard(self, session: str, event: str, state: str, payload: Mapping[str, Any]) -> None:
        """A main-thread hook of any session and the state it leaves, or a correction of that state. A subagent's hook
        speaks for no question, so the caller leaves it out."""
        lineage = self._holders.get(session)
        if lineage is None:
            return
        with self._lock:
            if event == "PreToolUse" and payload.get("tool_name") == ANSWER_HOOK[1]:
                self._asked[lineage] = Question(_first_question(payload), dialog=True)
            elif (question := self._asked.get(lineage)) is not None and _over(question, event, state):
                del self._asked[lineage]

    def of(self, lineage: str) -> Question | None:
        return self._asked.get(lineage)
