"""The prompts a session has scheduled for itself, so that one that fires is not taken for the operator.

Claude Code runs `UserPromptSubmit` when a session-scoped scheduled task fires (`CronCreate`,
`ScheduleWakeup`, `/loop`). That payload holds the bare prompt and nothing that says who sent it, so read
by its text alone (`attention.prompt_origin`) it is the operator typing. A lead's own check-in ended the
pause the operator had put on it days before (2026-12-31).

── WHERE THE ANSWER COMES FROM ───────────────────────────────────────────────
From the turn before. Every `Stop` lists what is still scheduled, prompts included (`session_crons`), and a
task can only fire once a turn has ended. So the last `Stop` always knew the prompt that fires now.

WHY NOT THE TRANSCRIPT. It gets a `scheduled_task_fire` entry, but not before the hook runs: measured on
2.1.358, a relay that starts slowly finds it and a fast one does not.

── WHAT IS KEPT ──────────────────────────────────────────────────────────────
`~/.local/state/tldrack/session-scheduled-prompts.json` (env `TLDRACK_SCHEDULED_PROMPTS_PATH`): per session, a
digest of each prompt's first `KEY_CHARS` characters, never its text. On disk, because a check-in can be
days away and the bridge restarts in between.

── WHAT IT CANNOT TELL ───────────────────────────────────────────────────────
The operator typing, word for word, a prompt that is also scheduled reads as the schedule. The cost is a
pause that holds until RESUME is pressed.
"""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Mapping
from pathlib import Path

from tldrack import paths
from tldrack.attention import prompt_origin
from tldrack.session_state_file import SessionStateFile, parse_session_map, serialize_session_map

SCHEDULED_PROMPTS_VERSION = 1
SCHEDULED_PROMPTS_FILE = "session-scheduled-prompts.json"

#: The origin of a prompt that fired by itself: the word a transcript's own `turnOrigin` has for it.
SCHEDULED = "scheduled"

#: How much of a prompt names it. `Stop` cuts a prompt at 1000 UTF-16 units and appends a marker, so the
#: first 500 characters are whole on both sides whatever they are made of.
KEY_CHARS = 500

_DIGEST = re.compile(r"[0-9a-f]{64}")


def resolve_scheduled_prompts_path() -> Path:
    env_path = os.environ.get("TLDRACK_SCHEDULED_PROMPTS_PATH")
    return Path(env_path) if env_path else paths.state_file(SCHEDULED_PROMPTS_FILE)


def prompt_key(prompt: object) -> str | None:
    """What names this prompt here, or None for one with no text. Pure."""
    text = prompt.strip()[:KEY_CHARS].rstrip() if isinstance(prompt, str) else ""
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest() if text else None


def scheduled_keys(payload: Mapping[str, object]) -> list[str] | None:
    """The keys of what a `Stop` says is still scheduled; None when it does not say (an older Claude Code,
    another client), which is no news rather than an empty list. Pure."""
    crons = payload.get("session_crons")
    if not isinstance(crons, list):
        return None
    keys = {prompt_key(cron.get("prompt")) for cron in crons if isinstance(cron, dict)}
    return sorted(key for key in keys if key is not None)


def clean_keys(value: object) -> list[str] | None:
    if not isinstance(value, list):
        return None
    return sorted({key for key in value if isinstance(key, str) and _DIGEST.fullmatch(key)}) or None


class ScheduledPromptStore(SessionStateFile[list[str]]):
    """`session -> keys of its scheduled prompts`, persisted. A session with none has no entry. The file, the
    lock, the tolerant load, `rename` and `forget`: owned by `session_state_file.py` — see the note there."""

    def __init__(self, path: Path) -> None:
        super().__init__(
            path,
            parse=lambda text: parse_session_map(text, clean_keys),
            serialize=lambda entries: serialize_session_map(entries, SCHEDULED_PROMPTS_VERSION),
            noun="scheduled prompts",
            plural="scheduled prompts",
            file_stem="session-scheduled-prompts",
        )

    def note_stop(self, session: str, payload: Mapping[str, object]) -> bool:
        """A main-thread turn ended: take its list as the whole truth. True when that changed something."""
        keys = scheduled_keys(payload)
        if keys is None:
            return False
        with self._lock:
            if self._entries.get(session, []) == keys:
                return False
            if keys:
                self._entries[session] = keys
            else:
                del self._entries[session]
            self._persist_locked()
            return True

    def origin(self, session: str, prompt: object) -> str:
        """Who wrote this `UserPromptSubmit` prompt: `attention.prompt_origin`, or `SCHEDULED` for one that
        reads as human and is on the session's own schedule."""
        origin = prompt_origin(prompt)
        if origin != "human":
            return origin
        key = prompt_key(prompt)
        with self._lock:
            return SCHEDULED if key is not None and key in self._entries.get(session, ()) else origin
