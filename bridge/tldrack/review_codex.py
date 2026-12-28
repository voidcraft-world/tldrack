"""A Codex conversation as review_evidence.py reads one: its rollout, said again in the shape of Claude Code's transcript.

ONE READER OF EVIDENCE. Whose edit it is, what a commit holds, what is foreign and what is secret is decided once, in
review_evidence.py, over Claude Code's entries. This module only translates, so no rule there has a second copy for Codex. It is
pure: it opens nothing, and the fence of the file is `codex_rollout.fenced_rollout`'s.

WHAT IS READ is the newest generation of the rollout, its `item_completed` records (the three generations: owned by
ledger/codex_fold.py). A prompt that only an older generation has makes the whole conversation unreadable (`read_rollout` is
None): half of what was asked is no evidence.

  · A TURN is `task_started` to `task_complete`, and its id is the turn's. Its first user message opens it. A later one was typed
    while it worked, so it opens nothing. A turn nobody prompted (`/compact`) is part of the one before.
  · THE REPLY is `task_complete`'s own last message. An interrupted turn has none, whatever it said before.
  · A COMMAND has its two times, its output and its exit from the record. Codex keeps about 64 KB of an output and cuts the rest.
  · AN EDIT is what `apply_patch` changed, hunk by hunk. A file that a shell command wrote is in no record: git shows it, and
    review_evidence.py names it as one that nobody explains.

IN THE ORDER IT HAPPENED. Codex writes a call down when it ends. Within a turn the calls are put back where they began, so a test
that ran before an edit is not read as one that ran after it.

IN DOUBT IT SAYS SO. A process that still runs has no record of its own, only its number in what a call printed; a patch that
failed may have changed something; a tool this module does not know may have written anything. Each becomes a call with no end or
no list of its changes, and the list of changed files is then not called complete.
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from tldrack.ledger.claude_fold import iso_epoch
from tldrack.ledger.codex_fold import INJECTED_PREFIXES, _text_of
from tldrack.permission_ledger import REJECT_MARKER

Json = dict[str, Any]

#: Codex cuts an output near 64 KB. One this long may have been cut.
OUTPUT_CUT_BYTES = 60_000
#: Tools that change no file, or whose work has an item of its own.
_KNOWN_TOOLS = frozenset(
    {"exec", "exec_command", "write_stdin", "shell", "shell_command", "local_shell", "apply_patch", "view_image", "web__run"}
    | {"wait", "sleep", "clock__sleep", "update_plan", "request_user_input", "request_user_input_async"}
)
_CALLS = ("function_call", "custom_tool_call")
_CALL_OUTPUTS = ("function_call_output", "custom_tool_call_output")
_SCRIPT_TOOL_RE = re.compile(r"\btools\.(\w+)")
_STILL_RUNS_RE = re.compile(r"\"session_id\":\s*(\d+)|running with session ID (\d+)")
_HUNK_RE = re.compile(r"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass(frozen=True)
class Rollout:
    """A Codex conversation in Claude Code's entries. `opening` is the entry of its newest prompted turn, None before one."""

    entries: tuple[Json, ...]
    opening: Json | None
    #: Its newest turn has no end yet.
    running: bool


def read_rollout(records: Iterable[Mapping[str, Any]], conversation: str) -> Rollout | None:
    """The records of one rollout, or of its end, translated. None when they are of a generation that is not read."""
    reading = _Reading(conversation)
    for record in records:
        payload = record.get("payload")
        if isinstance(payload, dict):
            reading.take(record, payload)
    return reading.result()


def patch_hunks(diff: object) -> list[Json] | None:
    """A unified diff as Claude Code's `structuredPatch`. None when its own line counts do not hold: it says nothing certain."""
    if not isinstance(diff, str):
        return None
    lines, at = diff.replace("\r\n", "\n").split("\n"), 0
    hunks: list[Json] = []
    while at < len(lines):
        head = _HUNK_RE.match(lines[at])
        at += 1
        if head is None:
            if hunks and lines[at - 1] and not lines[at - 1].startswith("\\"):
                return None
            continue  # the names of the files above the first one, or the end
        old, new = (int(count) if count is not None else 1 for count in (head[1], head[3]))
        body: list[str] = []
        while (old > 0 or new > 0) and at < len(lines):
            line = lines[at] or " "  # some writers leave a blank line of context bare
            at += 1
            if line[0] not in " +-\\":
                return None
            body.append(line)
            old -= line[0] in " -"
            new -= line[0] in " +"
        if old or new:
            return None
        hunks.append({"newStart": int(head[2]), "lines": body})
    return hunks or None


class _Reading:
    def __init__(self, conversation: str) -> None:
        self.conversation = conversation
        #: (turn, milliseconds, place in the file) → entry: the order they happened in.
        self.placed: list[tuple[tuple[int, float, int], Json]] = []
        self.turn, self.turn_id = 0, ""
        self.turns: dict[str, int] = {}
        self.opening: Json | None = None
        self.running = self.prompted = False
        #: Turns whose prompt an older generation has, and those whose prompt was read.
        self.older: set[int] = set()
        self.read: set[int] = set()
        self.processes: dict[str, tuple[int, float]] = {}
        self.ended: set[str] = set()

    def result(self) -> Rollout | None:
        if self.older - self.read:
            return None
        for process, (turn, at) in self.processes.items():
            if process not in self.ended:
                self._call(f"process-{process}", "Bash", {"command": ""}, turn, at)
        self.placed.sort(key=lambda one: one[0])
        return Rollout(tuple(entry for _, entry in self.placed), self.opening, self.running)

    # -- one record ----------------------------------------------------------------

    def take(self, record: Mapping[str, Any], payload: Json) -> None:
        kind, at = payload.get("type"), (iso_epoch(record.get("timestamp")) or 0.0) * 1000
        if record.get("type") == "event_msg":
            if kind == "task_started":
                self._started(payload.get("turn_id"))
            elif kind in ("task_complete", "turn_aborted"):
                self._over(payload, at)
            elif kind == "user_message":
                self.older.add(self.turn)
            elif kind == "item_completed" and isinstance(payload.get("item"), dict):
                self._item(payload, payload["item"], at)
        elif record.get("type") == "response_item":
            if kind in _CALLS:
                self._other_tools(payload, at)
            elif kind in _CALL_OUTPUTS:
                for found in _STILL_RUNS_RE.finditer(_text_of(payload.get("output"))):
                    self.processes.setdefault(found[1] or found[2], (self.turn, at))

    def _started(self, turn_id: object) -> None:
        self.turn += 1
        self.turn_id = turn_id if isinstance(turn_id, str) else ""
        self.turns[self.turn_id] = self.turn
        self.running, self.prompted = True, False

    def _over(self, payload: Json, at: float) -> None:
        self.running = False
        said = payload.get("last_agent_message")
        aborted = payload.get("type") == "turn_aborted"
        if not aborted and not (isinstance(said, str) and said.strip()):
            return
        content = [] if aborted else [{"type": "text", "text": said}]
        # The mark of a reply that is none: `review_evidence._final_reply`.
        more = {"isApiErrorMessage": True} if aborted else {}
        name = f"{self.turn_id or self.turn}.reply"
        self._put("assistant", {"id": name, "content": content}, self.turn, at, last=True, uuid=name, **more)

    def _item(self, payload: Json, item: Json, at: float) -> None:
        kind = item.get("type")
        began, ended = (_number(payload.get(name), at) for name in ("started_at_ms", "completed_at_ms"))
        if kind == "UserMessage":
            self._message(item, began)
        elif kind == "CommandExecution":
            self._command(item, self._turn_of(payload), began, ended)
        elif kind == "FileChange":
            self._change(item, self._turn_of(payload), began, ended)

    def _turn_of(self, payload: Json) -> int:
        """The turn a call began in: a command can end in a later one."""
        return self.turns.get(str(payload.get("turn_id")), self.turn)

    # -- what was said ---------------------------------------------------------------

    def _message(self, item: Json, at: float) -> None:
        self.read.add(self.turn)
        text = _text_of(item.get("content")).strip() or "(a message with no text)"
        if text.startswith(INJECTED_PREFIXES):
            return
        if self.prompted or not (self.running and self.turn_id):
            # Typed while the turn worked, or in a turn whose beginning was not read.
            queued = {"type": "queued_command", "prompt": text, "origin": {"kind": "human"}}
            self._put("attachment", {"content": ""}, self.turn, at, attachment=queued)
            return
        self.prompted = True
        self.opening = self._put("user", {"content": text}, self.turn, at, first=True, uuid=self.turn_id)

    # -- what was done ---------------------------------------------------------------

    def _command(self, item: Json, turn: int, began: float, ended: float) -> None:
        self.ended.add(str(item.get("process_id")))
        call, text = str(item.get("id")), item.get("aggregated_output")
        text = text if isinstance(text, str) else ""
        self._call(call, "Bash", {"command": _script(item.get("command"))}, turn, began)
        declined = item.get("status") == "declined"
        code = item.get("exit_code")
        failed = declined or item.get("status") == "failed" or (isinstance(code, int) and code != 0)
        cut = {"persistedOutputPath": ""} if len(text.encode("utf-8", "replace")) >= OUTPUT_CUT_BYTES else {}
        self._result(call, REJECT_MARKER if declined else text, cut, ended, errored=failed)

    def _change(self, item: Json, turn: int, began: float, ended: float) -> None:
        call, status, changes = str(item.get("id")), item.get("status"), item.get("changes")
        if status == "declined":
            return
        if status != "completed" or not isinstance(changes, dict):
            self._call(call, "Edit", {}, turn, began)  # with no result: something may have changed
            return
        for number, (path, change) in enumerate(changes.items()):
            for part, said in enumerate(_edits(path, change if isinstance(change, dict) else {})):
                one = f"{call}.{number}.{part}"
                self._call(one, "Edit", {"file_path": said["filePath"]}, turn, began)
                self._result(one, "", said, ended)

    def _other_tools(self, payload: Json, at: float) -> None:
        name, script = str(payload.get("name")), payload.get("input")
        names = _SCRIPT_TOOL_RE.findall(script) if name == "exec" and isinstance(script, str) else [name]
        for number, tool in enumerate(dict.fromkeys(names)):
            if tool not in _KNOWN_TOOLS:
                self._call(f"{payload.get('call_id')}.{number}", "Agent" if "agent" in tool else tool, {}, self.turn, at)

    # -- entries ---------------------------------------------------------------------

    def _call(self, call: str, name: str, given: Json, turn: int, at: float) -> None:
        block = {"type": "tool_use", "id": call, "name": name, "input": given}
        self._put("assistant", {"id": call, "content": [block]}, turn, at)

    def _result(self, call: str, text: str, said: Json, at: float, *, errored: bool = False) -> None:
        block = {"type": "tool_result", "tool_use_id": call, "content": text, "is_error": errored}
        self._put("user", {"content": [block]}, self.turn, at, toolUseResult=said)

    def _put(
        self, kind: str, message: Json, turn: int, at: float, *, first: bool = False, last: bool = False, **more: Any
    ) -> Json:
        stamp = datetime.fromtimestamp(at / 1000, timezone.utc).isoformat()
        entry = {"type": kind, "sessionId": self.conversation, "timestamp": stamp, "message": message, **more}
        place = float("-inf") if first else float("inf") if last else at
        self.placed.append(((turn, place, len(self.placed)), entry))
        return entry


def _number(value: object, default: float) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default


def _script(command: object) -> str:
    """What the shell was given: Codex records the shell's own argv around it."""
    if not isinstance(command, list):
        return command if isinstance(command, str) else ""
    words = [str(word) for word in command]
    return words[2] if len(words) == 3 and words[1] in ("-lc", "-c") else shlex.join(words)


def _edits(path: str, change: Json) -> list[Json]:
    """One file of a patch as the results of Claude Code's edits: a file that moved is two."""
    kind, content, moved = change.get("type"), change.get("content"), change.get("move_path")
    if kind == "add" and isinstance(content, str):
        return [{"type": "create", "filePath": path, "content": content}]
    if kind == "delete" and isinstance(content, str):
        lines = content.replace("\r\n", "\n").removesuffix("\n").split("\n") if content else []
        return [
            {"filePath": path, "structuredPatch": [{"newStart": 0, "lines": ["-" + line for line in lines]}] if lines else []}
        ]
    if kind == "update" and isinstance(moved, str) and moved:
        # The record has the lines that changed and not the file that moved, so of neither path can it say what it did.
        return [{"filePath": path}, {"filePath": moved}]
    return [{"filePath": path, "structuredPatch": patch_hunks(change.get("unified_diff")) if kind == "update" else None}]
