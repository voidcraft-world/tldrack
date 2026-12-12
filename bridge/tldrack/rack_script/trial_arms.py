"""Which arm of the runner trial each conversation was in: the comparison's record of who was where.

THE ARM IS TAKEN AT COLLECTION TIME, BY CONVERSATION. A session's arm is a fact of its launch
(`trial.py`: an opt-in bound to its lineage), but the comparison is read later, from the session
ledger, where a session is a conversation id and a tmux name means nothing. So the bridge writes the arm
down when it already knows both: at a Claude `UserPromptSubmit` on the `http` relay, the very answer
that names the runner to the `on` arm and does not to the `off` arm (`main.py`, beside `RUNNER_PROMPT`).
The line carries the conversation id the hook payload names (`session_id`), the arm, and the tmux name
at that moment. A rename later changes nothing: the conversation id is the key.

ONE LINE PER CONVERSATION AND ARM. A conversation logs a line the first time it is seen in an arm, and
again only if it is later seen in the OTHER arm (it should not happen: an opt-in is fixed at launch and
a resume is a new conversation id; if it does, the report counts that conversation as crossed and in
neither arm). Nothing is logged while the rack's switch is off, for a session of another kind, or for a
prompt whose answer cannot reach the agent: those conversations are in no arm, and the report names
them as unassigned rather than guessing.

APPEND-ONLY JSONL, READ BY THE LEDGER. `<state>/trial-arms.jsonl` (env `TLDRACK_TRIAL_ARMS_PATH`) is one
of the side ledgers the session ledger folds into `bridge_rows` (`ledger/side_ledgers.py`, source
`trial-arms`) and keeps for good; the comparison (`ledger/trial_arms.py`) reads it there. What a line
holds: `at`, the conversation id as `session_id` (so the ledger row's `session` is the conversation),
`arm`, and the tmux name as `tmux`. No prompt, no value, no path.

The bridge keeps which (conversation, arm) pairs it has written in memory, read back from the file at
start, so a prompt costs one set lookup and the file grows by one line per conversation. A write that
fails is a line on stderr: the hook's answer never waits on it or fails over it.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path

from tldrack import paths
from tldrack.rack_script.trial import ARMS

ARMS_FILE = "trial-arms.jsonl"
ARMS_PATH_ENV = "TLDRACK_TRIAL_ARMS_PATH"
#: The ledger's side-ledger source name for this file (`ledger/side_ledgers.py`).
SIDE_LEDGER_SOURCE = "trial-arms"
#: A conversation id as a hook names it (`session_costs.AGENT_SESSION_ID_RE`'s shape).
CONVERSATION_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
#: The most (conversation, arm) pairs held in memory; past it the oldest are forgotten, which at worst
#: writes one more line for a conversation seen again much later (the report reads the first).
MAX_REMEMBERED = 20_000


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


class TrialArmLog:
    """The writer. `note` is called on every answerable Claude prompt while the switch is on."""

    def __init__(self, path: Path, *, clock: Callable[[], float] = time.time) -> None:
        self._path = path
        self._clock = clock
        self._lock = threading.Lock()
        #: (conversation, arm) pairs already in the file, oldest first (dicts keep insertion order).
        self._written: dict[tuple[str, str], None] = {}
        self._load()

    @property
    def path(self) -> Path:
        return self._path

    def _load(self) -> None:
        try:
            with self._path.open("rb") as handle:
                for raw in handle:
                    pair = parse_line(raw)
                    if pair is not None:
                        self._remember(pair)
        except FileNotFoundError:
            return
        except OSError as err:
            print(f"tldrack: ignoring unreadable {self._path} ({err})", file=sys.stderr)

    def _remember(self, pair: tuple[str, str]) -> None:
        self._written[pair] = None
        while len(self._written) > MAX_REMEMBERED:
            del self._written[next(iter(self._written))]

    def note(self, conversation: object, arm: object, session: object) -> bool:
        """Log that `conversation` is in `arm`, once. True when a line was written."""
        if not isinstance(conversation, str) or not CONVERSATION_RE.match(conversation) or arm not in ARMS:
            return False
        pair = (conversation, str(arm))
        name = session if isinstance(session, str) and SESSION_RE.match(session) else None
        with self._lock:
            if pair in self._written:
                return False
            line = json.dumps(
                {"at": round(self._clock(), 3), "session_id": conversation, "arm": arm, "tmux": name},
                separators=(",", ":"),
            )
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                with self._path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
            except OSError as err:
                print(f"tldrack: could not log a trial arm to {self._path} ({err})", file=sys.stderr)
                return False
            self._remember(pair)
            return True
