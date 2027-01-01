"""Which turn a command was run in, as the agent's own hooks show it.

A command that an agent runs in its shell reaches the bridge with a pane and nothing else. That is enough to know the session
(`main.py` § `_pane_caller`), and for `tldrack turn quiet` that is all there is to know. A card (`project_map/cards.py`) stays, so it has
to be of one turn for good, and a pane does not say which: the command may come from a subagent, from a shell that a turn left
behind when it was cut off, or from a turn that is over.

THE HOOK BEFORE THE COMMAND SAYS IT. An agent tells the bridge of each tool call before it runs it (`PreToolUse`). The one that names
the command (NAMES_COMMAND) has the conversation, the turn, and whether a subagent makes the call. `note` keeps that, for one
command: `witnessed` gives it to the first request that comes, and to that same request sent again, by its `press`.

IT IS GONE AS SOON AS IT COULD BE WRONG: with the next prompt, with the end of the turn however it ends, and with a subagent's call of
the same command. Then the answer is a refusal, and the agent runs the command again. So nothing here is kept over a restart either.

WHAT NAMES THE TURN:

- Codex names it in the hook (`turn_id`).
- Claude names the prompt (`prompt_id`, since 2.1.336). The turn's own id is the uuid of the transcript's entry that opened it, as in
  the ledger, and that entry has to be of the same conversation and the same prompt. A transcript that was not written yet still
  ends in the turn before.
- An older Claude names no prompt. Then the entry only has to be another one than the turn that ended last had.

Only a hook that came with a pane is a witness. One that names its session in the URL is anybody's word, and can only end a turn.
A command in a script that the agent runs is in no hook, so it is refused: the hint says to run it by itself.

Memory only, and nothing of a command's text is kept.
"""

from __future__ import annotations

import re
import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from tldrack.findings import FINDING_STAMP_RE
from tldrack.ledger.claude_fold import INTERRUPT_PREFIX
from tldrack.transcript import _entry_text

#: `tldrack turn result`, with whatever options of `tldrack` stand between. What the activity hides is wider: owned by `activity.py`.
NAMES_COMMAND = re.compile(r"\btldrack(?:\s+-\S+)*\s+turn\s+result\b")
#: Hooks after which nothing that a turn started speaks for it. A compaction starts a session in the middle of a turn, and the next
#: call is a witness of its own.
ENDS = frozenset({"SessionStart", "SessionEnd", "Stop", "StopFailure", "Interrupt"})
#: Panes that are remembered. A closed one says nothing, so the oldest goes.
PANES_MAX = 256

#: Why a request is of no turn, by code.
REFUSALS = {
    "no_turn": "no turn is running in this session: it ended, or it was cut off",
    "not_main": "a subagent ran this: only the session itself says what came of its turn",
    "unproven_turn": "nothing shows which turn runs this: run `tldrack turn result` by itself, as one shell command",
}


class NoTurn(Exception):
    """No turn is proved. `code` is one of REFUSALS, whose sentence is the message."""

    def __init__(self, code: str) -> None:
        super().__init__(REFUSALS[code])
        self.code = code


@dataclass(frozen=True)
class RunningTurn:
    """A turn that was seen to run a command: the conversation, and the id that its own client gives the turn."""

    conversation: str
    turn: str


@dataclass(frozen=True)
class _Call:
    session: str
    conversation: object
    turn: object
    prompt: object
    subagent: bool
    press: str | None = None


class TurnWitness:
    """`opening` gives the transcript's entry that opened a session's turn, as of its last read. `reread` reads what the transcript
    has since: a turn that is cut off says so there and in no hook. `running` says whether a session is in a turn."""

    def __init__(
        self,
        *,
        opening: Callable[[str], Mapping[str, Any] | None],
        reread: Callable[[str], object],
        running: Callable[[str], bool],
    ) -> None:
        self._opening = opening
        self._reread = reread
        self._running = running
        self._lock = threading.Lock()
        self._calls: OrderedDict[str, _Call] = OrderedDict()
        #: By session, the entry that opened the turn that ended last.
        self._over: OrderedDict[str, object] = OrderedDict()

    def note(self, session: str, pane: str | None, event: str, payload: Mapping[str, Any], *, subagent: bool) -> None:
        """One hook. `pane` is None when it did not come with one."""
        if event == "PreToolUse":
            if pane is not None and _names_command(payload):
                call = _Call(session, payload.get("session_id"), payload.get("turn_id"), payload.get("prompt_id"), subagent)
                with self._lock:
                    _keep(self._calls, pane, call)
        elif not subagent and (event in ENDS or event == "UserPromptSubmit"):
            over = (self._opening(session) or {}).get("uuid") if event == "Stop" else None
            with self._lock:
                for held in [held for held, call in self._calls.items() if held == pane or call.session == session]:
                    del self._calls[held]
                if over is not None:
                    _keep(self._over, session, over)

    def witnessed(self, session: str, pane: str, press: str) -> RunningTurn:
        """The turn whose main thread ran the command that sent `press`. Raises NoTurn."""
        if not self._running(session):
            raise NoTurn("no_turn")
        with self._lock:
            call = self._calls.get(pane)
            if call is None or call.press not in (None, press):
                raise NoTurn("unproven_turn")
            if call.subagent:
                raise NoTurn("not_main")
            self._calls[pane] = replace(call, press=press)
            over = self._over.get(session)
        turn = call.turn if call.turn is not None else self._opened_by(session, call, over)
        if not isinstance(call.conversation, str) or not isinstance(turn, str) or not FINDING_STAMP_RE.fullmatch(turn):
            raise NoTurn("unproven_turn")
        return RunningTurn(call.conversation, turn)

    def _opened_by(self, session: str, call: _Call, over: object) -> object:
        """The id of Claude's turn (module note), or None."""
        self._reread(session)
        opening = self._opening(session) or {}
        if _entry_text(dict(opening)).startswith(INTERRUPT_PREFIX):
            raise NoTurn("no_turn")
        if opening.get("sessionId") != call.conversation:
            return None
        proved = opening.get("promptId") == call.prompt if call.prompt is not None else opening.get("uuid") != over
        return opening.get("uuid") if proved else None


def _names_command(payload: Mapping[str, Any]) -> bool:
    asked = payload.get("tool_input")
    command = asked.get("command") if payload.get("tool_name") == "Bash" and isinstance(asked, dict) else None
    return isinstance(command, str) and NAMES_COMMAND.search(command) is not None


def _keep(held: OrderedDict[str, Any], key: str, value: object) -> None:
    held[key] = value
    held.move_to_end(key)
    while len(held) > PANES_MAX:
        held.popitem(last=False)
