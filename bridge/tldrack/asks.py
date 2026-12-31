"""A question that waits for the operator, laid over what the hooks report.

THE BUG THIS EXISTS FOR (2026-12-25). Two Codex sessions asked their questions and were nowhere to be found. One had asked with a
tool and slept in a loop until the answer came: each sleep is a tool call, so the row said `busy`. The other had ended its turn
on its questions, so the row said `free` and was filed as completed.

AN ASK IS KEPT BESIDE THE STATE, NEVER WRITTEN INTO IT. The hooks go on saying what the agent does, `StatusStore` goes on
storing that, and the row shows `attention` while an ask is open (`shown_state`). When the ask ends the row is at once what the
hooks say it is. Written into the state it would be overwritten: by the next sleep, or by the arbiter, which knows a turn is over.

── TWO WAYS TO ASK ───────────────────────────────────────────────────────────
**With a tool** (`TOOL`): Codex's `request_user_input_async`, which returns at once and leaves the turn running, and
`request_user_input`, which returns the answer. Observed on codex-cli 0.180.0, from its hooks, its rollout and its pane:

- `PreToolUse` has the questions, and a `tool_use_id` that is the call's id. The `PostToolUse` of the async tool follows at once
  with `{"accepted":true}`: that is no answer. The other tool's own `PostToolUse` is one.
- A picked answer is a `UserPromptSubmit` in the same turn, `<send_user_message_question_reply>` over a JSON list whose
  `questionItemId` names the call and the question's index. The other questions stay open.
- A typed message, whatever it says, drops every open question. So does Esc (`Interrupt`), and so does the end of the turn.
- A question that is skipped fires no hook and writes no record. The pane's title alone says it: it reads "Action Required"
  while a question is open (`seen_title`).

**With its last message** (`CLOSING`): a turn that ends on a question, as `closing_ask.py` reads it. It stays until the operator
writes, also through a turn that a background task, a rack wake or another session started (`attention.py` `prompt_origin`).
Claude hands its hook a background task's prompt as the bare `<task-notification>`, with no line before it (2.1.358). An ask with a tool that the turn ended on, with no
work after it, becomes one: Codex drops its panel and the agent still waits. With work after it, the agent went on without the
answer, and the turn's end is an ordinary one.

── WHO READS WHICH ───────────────────────────────────────────────────────────
The rows the operator sees, the phone and FOR YOU read the shown state. What acts on a turn's END reads `turn_state`: a LEAD's
watcher, the pane typist, a playbook's engine, `/wait`. Their session has finished its turn and can be typed into, and with a
closing ask shown to them a lead would never be woken. An ask with a tool is `attention` to them too: a line typed into that
pane would drop the questions.

`at` is when the question was asked, and the row's age counts from it. A sleep changes nothing, so one ask is one notice.

── ANSWERED IN THE INBOX ─────────────────────────────────────────────────────
A LEAD often asks the same thing twice: as a decision in the inbox (`inbox.py`) and with its last message. The operator answers
the first, and only a prompt ended the second: a row went on asking for 16 minutes after its answer (2026-12-28). So the
operator's answer to a session's decision ends its closing ask at once (`inbox_settled`):

- The decision has to be BEHIND the ask: asked before the session's last message, and answered after it. One that was asked
  later, or answered earlier, says nothing of that message. An ask with no decision behind it waits for the operator's prompt.
- Whether the text and the decision ask the same is not read. ONE answer ends the ask, also while other decisions are open:
  those stay in the inbox, which the lead's row counts. An answer the lead has to act on wakes it, and the message that ends
  that turn asks again if it still waits.
- A dismissal is the operator's word on the question too, and ends it. A deferral is none, and neither is the asker's withdrawal.
- An ask with a tool is a panel in the pane, which no inbox answer closes.

A LEAD's worker is asked about by its lead, never by its last message (main.py `_handle_hook`): it ends turns on questions to it.

A RESTART loses the store, so the ask is read again from the session's own record: `codex_ask` for a rollout, and the closing
text for Claude. Nothing is kept on disk for it. The inbox's answers are on disk, with their times, so one that ended the ask
before the restart ends it again. Tests: `tests/test_asks.py`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from tldrack.attention import prompt_origin
from tldrack.closing_ask import closing_asks

TOOL, CLOSING = "tool", "closing"

ASYNC_TOOL = "request_user_input_async"
BLOCKING_TOOL = "request_user_input"
ASK_TOOLS = frozenset({ASYNC_TOOL, BLOCKING_TOOL})
#: Calls that only pass the time. The hooks and the rollout spell the clock's tool differently.
WAIT_TOOLS = frozenset({"clocksleep", "sleep", "clock.sleep", "wait"})

#: What the row says when nothing else has. Never the question: a message can reach a surface that shows no agent's text.
MESSAGE = "Waiting for your answer"

#: What Codex puts in the pane's title while a question is open, and how the title starts while the agent works.
TITLE_ASKS = "Action Required"
_TITLE_WORKS = re.compile(r"^[\u2801-\u28ff] ")

_REPLY = re.compile(r"\s*<send_user_message_question_reply>\s*(.*?)\s*</send_user_message_question_reply>\s*", re.DOTALL)

#: Hooks that end the turn or the conversation with no question left open in it.
_ENDS = frozenset({"Interrupt", "StopFailure", "SessionEnd"})

#: How much of a rollout's end is read after a restart. A turn that wrote more since it asked has worked on.
ROLLOUT_TAIL_BYTES = 8 * 1024 * 1024

Question = tuple[str, int]
#: When an inbox decision was asked and when the operator settled it, both by the wall clock.
Settled = tuple[float, float]


@dataclass(frozen=True)
class Ask:
    by: str  # TOOL or CLOSING
    at: float  # when it was asked, on the monotonic clock
    questions: frozenset[Question] = frozenset()  # those still open, of an ask with a tool
    worked: bool = False  # the agent worked on after it asked
    titled: bool = False  # the pane's title has shown it
    # A closing ask's: when the session's last message came, by the wall clock, as the inbox's times are. A later turn that
    # leaves the ask open moves it, and it is the same ask.
    said: float = field(default=0.0, compare=False)


def _name(tool: object) -> str:
    return tool if isinstance(tool, str) else ""


def _questions(call: object, tool_input: object) -> frozenset[Question]:
    asked = tool_input.get("questions") if isinstance(tool_input, Mapping) else None
    count = len(asked) if isinstance(asked, list) and asked else 1
    return frozenset((call if isinstance(call, str) else "", index) for index in range(count))


def _answered(prompt: object) -> frozenset[Question] | None:
    """The questions a picked answer names, or None when `prompt` is no picked answer or cannot be read as one."""
    found = _REPLY.fullmatch(prompt) if isinstance(prompt, str) else None
    if found is None:
        return None
    try:
        named = [json.loads(one["questionItemId"]) for one in json.loads(found[1])]
        return frozenset((str(call), int(index)) for _tool, call, index in named)
    except (ValueError, TypeError, KeyError):
        return None


def _asked(ask: Ask | None, call: object, tool_input: object, now: float) -> Ask:
    more = _questions(call, tool_input)
    if ask is not None and ask.by == TOOL:  # asked in the same wait: one ask, since the first
        return replace(ask, questions=ask.questions | more, worked=False)
    return Ask(TOOL, now, more)


def _used_tool(ask: Ask | None, tool: str) -> Ask | None:
    if ask is None or ask.by != TOOL or ask.worked or tool in WAIT_TOOLS or tool in ASK_TOOLS:
        return ask
    return replace(ask, worked=True)


def _prompted(ask: Ask | None, prompt: object, origin: str) -> Ask | None:
    if ask is None or (ask.by == CLOSING and origin != "human"):
        return ask  # a background task, a wake or another session wrote it: the operator has not answered
    answered = _answered(prompt)
    if ask.by == TOOL and answered:
        left = ask.questions - answered
        # It was answered in part and goes on: whether it still waits at the turn's end is its last message's to say.
        return replace(ask, questions=left, worked=True) if left else None
    return None


def _turn_over(ask: Ask | None, closing: object, now: float, wall: float, *, reads_closing: bool) -> Ask | None:
    """The ask a finished turn leaves. `reads_closing`: its last message is the operator's to read."""
    waits = ask is not None and (ask.by == CLOSING or not ask.worked)
    if waits or (reads_closing and closing_asks(closing)):
        return Ask(CLOSING, ask.at if ask is not None else now, said=wall)
    return None


def inbox_settled(ask: Ask | None, settled: Iterable[Settled]) -> Ask | None:
    """The ask once the operator settled these decisions of its session (module note § ANSWERED IN THE INBOX). Pure."""
    if ask is None or ask.by != CLOSING:
        return ask
    return None if any(asked <= ask.said <= answered for asked, answered in settled) else ask


def after(
    ask: Ask | None,
    event: str,
    payload: Mapping[str, Any],
    state: str,
    now: float,
    *,
    wall: float = 0.0,
    reads_closing: bool = True,
    origin: str | None = None,
) -> Ask | None:
    """The session's ask after one main-thread hook. Pure.

    `state` is what the hook makes of the session: a `Stop` that is answered with more work is `busy` and ends no turn.
    `now` and `wall` are the two clocks at this moment. `origin` is who wrote the prompt, where the caller knows more
    than its text says (scheduled_prompts.py)."""
    if event in _ENDS:
        return None
    if event == "SessionStart":
        return ask if payload.get("source") == "compact" else None
    if event == "UserPromptSubmit":
        prompt = payload.get("prompt")
        return _prompted(ask, prompt, origin or prompt_origin(prompt))
    if event == "Stop":
        if state == "busy":
            return ask
        return _turn_over(ask, payload.get("last_assistant_message"), now, wall, reads_closing=reads_closing)
    tool = _name(payload.get("tool_name"))
    if event == "PreToolUse":
        if tool in ASK_TOOLS:
            return _asked(ask, payload.get("tool_use_id"), payload.get("tool_input"), now)
        return _used_tool(ask, tool)
    if event == "PostToolUse" and tool == BLOCKING_TOOL and ask is not None and ask.by == TOOL:
        call = payload.get("tool_use_id")
        left = frozenset(one for one in ask.questions if one[0] != (call if isinstance(call, str) else ""))
        return replace(ask, questions=left) if left else None
    return ask


def seen_title(ask: Ask, title: object) -> Ask | None:
    """The ask once its pane's title was read: the only word of a question that was skipped. A title that never showed the
    ask, on a Codex that is set to write another one, says nothing."""
    if ask.by != TOOL or not isinstance(title, str):
        return ask
    if TITLE_ASKS in title:
        return ask if ask.titled else replace(ask, titled=True)
    return None if ask.titled else ask


# ── What a row says ──


def shown_state(state: str | None, ask: Ask | None) -> str | None:
    return "attention" if ask is not None else state


def row_fields(state: str, at: float, message: str | None, ask: Ask | None, now: float) -> dict[str, Any]:
    """The four fields of a session's row that an ask decides. `asking` is null with none; its `turn` is the state under it."""
    if ask is None:
        return {"state": state, "age_seconds": round(now - at, 1), "message": message, "asking": None}
    return {
        "state": "attention",
        "age_seconds": round(max(0.0, now - ask.at), 1),
        "message": message or MESSAGE,
        "asking": {"by": ask.by, "turn": state},
    }


def turn_state(row: Mapping[str, Any]) -> Any:
    """What a reader that acts on a turn's end goes by (module note § WHO READS WHICH)."""
    asking = row.get("asking")
    return asking["turn"] if asking and asking["by"] == CLOSING else row.get("state")


def turn_rows(rows: Iterable[dict]) -> list[dict]:
    return [{**row, "state": turn_state(row)} if row.get("asking") else row for row in rows]


# ── After a restart: a Codex conversation's own record ──


@dataclass(frozen=True)
class CodexAsk:
    running: bool  # the turn is not over
    ask: Ask


def codex_ask(
    records: Iterable[Mapping[str, Any]],
    title: object,
    *,
    now: float,
    wall: float,
    reads_closing: bool = True,
    settled: Collection[Settled] = (),
) -> CodexAsk | None:
    """The ask the newest turn of a rollout left open, or None. Pure. `now` and `wall` are the two clocks at this moment: a
    record has the wall's. The same rules as the hooks', over the records that stand for them, with the inbox's `settled`
    decisions in between, each where it came."""
    ask: Ask | None = None
    running = False
    calls: dict[str, str] = {}
    for record in records:
        payload = record.get("payload")
        if not isinstance(payload, Mapping):
            continue
        stamp = _stamp(record.get("timestamp"))
        written = min(wall, stamp) if stamp is not None else wall
        at = now - (wall - written)
        ask = inbox_settled(ask, (one for one in settled if one[1] <= written))
        kind = payload.get("type")
        if record.get("type") == "event_msg":
            if kind == "task_started":
                running = True
            elif kind == "turn_aborted":
                ask, running = None, False
            elif kind == "task_complete":
                ask = _turn_over(ask, payload.get("last_agent_message"), at, written, reads_closing=reads_closing)
                running = False
            elif kind == "item_completed" and (text := _user_text(payload.get("item"))) is not None:
                ask = _prompted(ask, text, prompt_origin(text))
        elif record.get("type") == "response_item" and kind in ("function_call", "custom_tool_call", "local_shell_call"):
            tool, call = _name(payload.get("name")), payload.get("call_id")
            if tool in ASK_TOOLS:
                if isinstance(call, str):
                    calls[call] = tool
                ask = _asked(ask, call, _object(payload.get("arguments")), at)
            else:
                ask = _used_tool(ask, tool)
        elif (
            record.get("type") == "response_item"
            and kind == "function_call_output"
            and calls.get(str(payload.get("call_id"))) == BLOCKING_TOOL
        ):
            ask = after(ask, "PostToolUse", {"tool_name": BLOCKING_TOOL, "tool_use_id": payload.get("call_id")}, "busy", at)
    ask = inbox_settled(ask, settled)
    if ask is None:
        return None
    if ask.by == TOOL and running and isinstance(title, str) and _TITLE_WORKS.match(title) and TITLE_ASKS not in title:
        return None  # it was skipped: the title says the agent works and asks nothing
    return CodexAsk(running, ask)


def _stamp(text: object) -> float | None:
    try:
        return datetime.fromisoformat(text).timestamp() if isinstance(text, str) else None
    except ValueError:
        return None


def _object(text: object) -> object:
    try:
        return json.loads(text) if isinstance(text, str) else None
    except ValueError:
        return None


def _user_text(item: object) -> str | None:
    if not isinstance(item, Mapping) or item.get("type") != "UserMessage":
        return None
    parts = item.get("content")
    return "".join(str(part.get("text", "")) for part in parts if isinstance(part, Mapping)) if isinstance(parts, list) else ""
