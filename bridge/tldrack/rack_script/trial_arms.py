"""What the ended runner trial recorded: which arm each conversation was in, and how to read it back.

Until 2026-12-31 a launch could opt one session into the script runner, and the bridge logged which arm each
conversation was in, `on` or `off` (`access.py` says why that ended). NOTHING WRITES THIS FILE ANY MORE. What it
holds is kept: `<state>/trial-arms.jsonl` (env `TLDRACK_TRIAL_ARMS_PATH`) is still one of the side ledgers the session
ledger folds into `bridge_rows` (`ledger/side_ledgers.py`, source `trial-arms`) and keeps for good, and the comparison
(`ledger/trial_arms.py`) reads it there.

A line holds `at`, the conversation id as `session_id` (so the ledger row's `session` is the conversation), `arm`, and
the tmux name at that moment as `tmux`. No prompt, no value, no path. A conversation has one line per arm it was seen
in; one seen in both is counted as crossed, in neither.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from pathlib import Path

from tldrack import paths

#: The two arms: launched with the runner's opt-in, or without it.
ARM_ON, ARM_OFF = "on", "off"
ARMS = (ARM_ON, ARM_OFF)

ARMS_FILE = "trial-arms.jsonl"
ARMS_PATH_ENV = "TLDRACK_TRIAL_ARMS_PATH"
#: The ledger's side-ledger source name for this file (`ledger/side_ledgers.py`).
SIDE_LEDGER_SOURCE = "trial-arms"
#: A conversation id as a hook names it (`session_costs.AGENT_SESSION_ID_RE`'s shape).
CONVERSATION_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


def resolve_arms_path(env: Mapping[str, str] | None = None) -> Path:
    override = (os.environ if env is None else env).get(ARMS_PATH_ENV)
    return Path(override).expanduser() if override else paths.state_file(ARMS_FILE)


def parse_line(raw: str | bytes) -> tuple[str, str] | None:
    """`(conversation, arm)` of one log line, or None for anything that is not one."""
    try:
        row = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(row, dict):
        return None
    conversation, arm = row.get("session_id"), row.get("arm")
    if not isinstance(conversation, str) or not CONVERSATION_RE.match(conversation) or arm not in ARMS:
        return None
    return conversation, arm
