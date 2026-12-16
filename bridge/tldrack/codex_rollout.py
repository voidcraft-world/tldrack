"""Bounded, profile-fenced reads of Codex's best-effort rollout metadata.

The rollout format can change. Missing or unfamiliar records yield no evidence;
they must never silently suppress a human approval prompt.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from uuid import UUID

from tldrack.transcript import json_object

APPROVAL_TAIL_BYTES = 8 * 1024 * 1024


def fenced_rollout(path: object, config_dir: str, session_id: object) -> Path | None:
    """THE fence every rollout read passes: the resolved file when `path` is the rollout of the conversation
    `session_id` inside `config_dir`'s sessions directory, else None. Never opens it."""
    if not isinstance(path, str) or not isinstance(session_id, str):
        return None
    try:
        UUID(session_id)
        source = Path(path).expanduser().resolve()
        root = Path(config_dir).expanduser().resolve() / "sessions"
        source.relative_to(root)
        if not source.name.startswith("rollout-") or not source.name.endswith(f"-{session_id}.jsonl"):
            return None
        return source if source.is_file() else None
    except (OSError, ValueError, RuntimeError):
        return None


def read_codex_records(
    path: object, config_dir: str, session_id: object, max_bytes: int, *, reverse: bool = False
) -> Iterator[dict]:
    for _, entry in positioned_records(path, config_dir, session_id, max_bytes, reverse=reverse):
        yield entry


def positioned_records(
    path: object, config_dir: str, session_id: object, max_bytes: int, *, reverse: bool = False
) -> Iterator[tuple[int, dict]]:
    """Committed records with their absolute end offsets. The profile and byte cap come from the bridge."""
    source = fenced_rollout(path, config_dir, session_id)
    if source is None:
        return
    try:
        with source.open("rb") as handle:
            start = max(0, handle.seek(0, 2) - max_bytes)
            handle.seek(start)
            data = handle.read(max_bytes)
    except OSError:
        return
    lines = data.splitlines(keepends=True)
    end = start + len(data)
    if start and lines:
        start += len(lines[0])
        lines = lines[1:]
    for line in reversed(lines) if reverse else lines:
        if reverse:
            offset = end
            end -= len(line)
        else:
            start += len(line)
            offset = start
        if not line.endswith(b"\n"):
            continue  # The writer has not committed this record yet.
        entry = json_object(line)
        if entry is not None:
            yield offset, entry


def codex_uses_auto_review(payload: dict, config_dir: str) -> bool:
    """Only a matching current turn can identify non-human local-tool review.

    App/MCP tools can override the turn's reviewer; leave those as attention.
    Config files are insufficient: a running session can override their values.
    """
    turn_id = payload.get("turn_id")
    if not isinstance(turn_id, str) or not turn_id or payload.get("tool_name") not in ("Bash", "apply_patch"):
        return False
    for entry in read_codex_records(
        payload.get("transcript_path"), config_dir, payload.get("session_id"), APPROVAL_TAIL_BYTES, reverse=True
    ):
        if entry.get("type") == "turn_context":
            context = entry.get("payload")
            return (
                isinstance(context, dict)
                and context.get("turn_id") == turn_id
                and context.get("approvals_reviewer") == "auto_review"
            )
    return False
