"""Read a Codex turn's final reply, and the prompt that opened it, for the local open-work judge.

Claude's transcript tracker must not parse Codex rollouts. This reader accepts only
the named conversation inside a configured Codex profile's sessions directory,
and never treats commentary, analysis or a previous turn as the closing reply.

The prompt is read in the same pass: until 2026-12-05 a Codex turn had none, so its verdict could
never say the turn answered a question (open_work.py § An answer to read) and no request-reading
question version could be asked of it. A turn starts at `task_started`; its prompt is the user
message after that, in any of the three generations the rollout may hold (ledger/codex_fold.py owns
the table), minus what Codex injects itself.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace

from tldrack.codex_rollout import positioned_records
from tldrack.ledger.claude_fold import iso_epoch
from tldrack.ledger.codex_fold import INJECTED_PREFIXES, _text_of
from tldrack.transcript import Closing, closing_of

#: A turn's records, tools and all, run to megabytes; its opening prompt sits at their start. The same
#: bound as the reviewer read (`codex_rollout.APPROVAL_TAIL_BYTES`). A turn longer than this has a
#: closing and no request.
TAIL_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class CodexTurn:
    """The current turn as the rollout's tail shows it. `request` is the prompt's raw text: whether a
    person typed it is open_work.py's reading (`typed_request`), as it is for a Claude prompt."""

    closing: Closing | None = None
    request: str | None = None
    turn_id: str | None = None
    turn_sha: str | None = None
    completed_at: float | None = None
    earlier_reply: bool = False


NO_TURN = CodexTurn()


def read_codex_turn(path: object, config_dir: str, session_id: object) -> CodexTurn:
    """Bounded read; config_dir comes from bridge configuration, never the hook."""
    turn = NO_TURN
    closing = None
    earlier_reply = False
    for offset, entry in positioned_records(path, config_dir, session_id, TAIL_BYTES):
        previous = turn
        turn = fold_codex_turn(turn, entry)
        if turn is previous:
            continue
        # A task_complete echo appended after Stop belongs to the preceding final answer.
        if turn.closing and entry.get("type") == "event_msg" and previous.closing == turn.closing:
            continue
        earlier_reply |= closing is not None
        closing = (offset, entry) if turn.closing else None
    if closing is None:
        return turn
    # A repeated answer in the same conversation has a different byte position. Include the
    # request and turn id too, even for question versions that judge only the reply.
    identity = json.dumps([turn.turn_id, turn.request, closing])
    return replace(
        turn,
        turn_sha=hashlib.sha256(identity.encode()).hexdigest(),
        completed_at=iso_epoch(closing[1].get("timestamp")),
        earlier_reply=earlier_reply,
    )


def _prompt(turn: CodexTurn, content: object) -> CodexTurn:
    """`turn` after a user message: no closing yet, and the message as its request unless Codex wrote it."""
    text = _text_of(content).strip()
    typed = bool(text) and not text.startswith(INJECTED_PREFIXES)
    return CodexTurn(request=text if typed else turn.request, turn_id=turn.turn_id)


def fold_codex_turn(turn: CodexTurn, entry: dict) -> CodexTurn:
    payload = entry.get("payload")
    if not isinstance(payload, dict):
        return turn
    kind = payload.get("type")
    if entry.get("type") == "event_msg":
        if kind == "task_started":
            turn_id = payload.get("turn_id")
            return CodexTurn(turn_id=turn_id) if isinstance(turn_id, str) else NO_TURN
        if kind == "turn_aborted":
            return replace(turn, closing=None)
        if kind == "user_message":
            return _prompt(turn, payload.get("message"))
        item = payload.get("item")
        if kind == "item_completed" and isinstance(item, dict) and item.get("type") == "UserMessage":
            return _prompt(turn, item.get("content"))
        if kind == "task_complete":
            text = payload.get("last_agent_message")
            return replace(turn, closing=closing_of(text)) if isinstance(text, str) and text.strip() else turn
    if entry.get("type") == "response_item":
        if kind in ("function_call", "custom_tool_call"):
            return replace(turn, closing=None)
        if kind == "message" and payload.get("role") == "user":
            return _prompt(turn, payload.get("content"))
        if kind == "message" and payload.get("role") == "assistant":
            if payload.get("phase") != "final_answer":
                return replace(turn, closing=None)
            content = payload.get("content")
            text = "\n".join(
                block["text"]
                for block in (content if isinstance(content, list) else [])
                if isinstance(block, dict) and block.get("type") == "output_text" and isinstance(block.get("text"), str)
            )
            return replace(turn, closing=closing_of(text) if text.strip() else None)
    return turn
