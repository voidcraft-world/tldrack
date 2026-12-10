"""A lead's key: what lets a LEAD verb act for a run, wherever the lead's conversation now runs.

WHY A KEY. A LEAD verb used to be authorized by the session its pane named: the bridge resolved `X-VC-Pane`
(or the `session` the CLI sent) to a live rack row and read the lead identity off its lineage stamp. That ties
the lead's authority to a tmux pane, and a lead's conversation does not stay in one. Claude resumes a
conversation in another host (a background host, a terminal, a restore into a new session), and there
`$TMUX` and `$TMUX_PANE` are unset: the resumed lead could not even read `lead status` for its own run, and
any process that could name the old pane could speak as the lead. So the authority is a credential instead,
bound to the lead's lineage, and the pane is only ever a hint.

WHAT IT IS. A random 256-bit token per lead identity. `rack.sqlite` keeps only its SHA-256 (`lead_keys`,
rack_db.py V8), with the conversation it was issued to and a generation that counts rotations. The token
itself exists in exactly one place: a file named by the SHA-256 of that conversation id, 0600 inside a 0700
directory under the STATE role (`key_dir`). The state role, because a key is something the bridge writes and
could lose (a lost key is one verified rebind away), and because the data role may be a directory the
operator syncs or commits.

HOW THE LEAD FINDS IT. Claude Code puts its conversation id in every command it runs (`CONVERSATION_ENV`), and
that id survives a resume, in tmux or not. The CLI hashes it, reads the file and sends the token in
`KEY_HEADER` on every LEAD verb (lead/cli.py). The launch knows the conversation before the lead does: it
starts Claude with `--session-id <uuid>` it minted, writes the file first, then spawns.

WHEN IT CHANGES.
- Launch: a new identity gets a key bound to the conversation the launch minted.
- RESUME (a fresh lead wearing a run's identity) and `lead adopt` (a launched lead taking a run over): the
  run's identity is re-issued to the new conversation. The old conversation's file is deleted and its digest
  replaced, so a lead still running somewhere else (the case this exists for) loses its authority at once.
  One conversation holds one key: an issue revokes any other identity bound to that conversation, which is
  how an adopter's own launch key goes.
- `lead end`: revoked, and its file deleted. An ended lead's key never comes back through a rebind.
- A verified rebind (`lead bind`, which the CLI runs by itself when it finds no key): a lead launched before
  keys existed, or one whose conversation changed in its own pane. The bridge re-issues only when the pane
  resolves to a live row wearing a lead identity AND the conversation the CLI names is the one that row's
  own hooks reported (session_records.py `agent_session_id`). Two observations, one of them the agent CLI's.

ROLES. A key authorizes the LEAD verbs (`LEAD_VERBS` below) for its identity's run and nothing else: worker
verbs stay on the worker's pane and lineage (a worker is spawned into tmux by the bridge and never moves),
and the operator's verbs (`OPERATOR_VERBS`) refuse any request that carries a key, because an agent holding
one is an agent.

WHAT IT IS NOT. Every agent on the rack runs as the operator's user, so a process that reads this account's
files can read a key, as it can read rack.sqlite (decision_secret.py owns that caveat). The key closes the
accidents and the cheap claims: a pane name, a reused session name, a lead in a pane it no longer runs in, an
old lead after adoption. It is never written into a prompt, a status, `/lead/state`, an HTTP answer or a log
line; the tests check each.
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from tldrack import paths
from tldrack.rack_db import RackDb

KEY_HEADER = "X-VC-Lead-Key"
#: The conversation id Claude Code exports to every command it runs, in tmux or not.
CONVERSATION_ENV = "CLAUDE_CODE_SESSION_ID"
KEY_DIR_NAME = "lead-keys"
TOKEN_BYTES = 32
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}")
CONVERSATION_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")

#: Who may call which `POST /lead/<verb>` (lead/service.py `LEAD_VERBS` is every verb; this splits them).
LEAD_VERBS = frozenset(
    {
        "status",
        "whoami",
        "start",
        "step",
        "spawn",
        "tell",
        "drop",
        "question",
        "escalate",
        "close",
        "merge",
        "peek",
        "abandon",
        "nudge",
        "end",
        "adopt",
        "cap",
    }
)
WORKER_VERBS = frozenset({"brief", "ask", "progress", "ready", "report"})
OPERATOR_VERBS = frozenset({"launch", "models", "merge-mode"})
#: The verified rebind: from the lead's own pane, never with a key (it is how a key is got).
BIND_VERB = "bind"


def key_dir() -> Path:
    """Where key files live: the bridge writes here, the CLI reads here, both through this one function."""
    return paths.state_dir(create=False) / KEY_DIR_NAME


def conversation_ok(value: object) -> bool:
    return isinstance(value, str) and CONVERSATION_RE.fullmatch(value) is not None


def new_conversation() -> str:
    """A conversation id for a launch to start Claude with (`--session-id`)."""
    return str(uuid.uuid4())


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def key_file(directory: Path, conversation: str) -> Path:
    """The file a conversation's key lives in. Named by a hash, so the directory names no conversation."""
    return directory / f"{hashlib.sha256(conversation.lower().encode()).hexdigest()}.key"


def read_key(directory: Path, conversation: object) -> str | None:
    """The key the bridge left for this conversation, or None. What the CLI calls; never raises."""
    if not conversation_ok(conversation):
        return None
    try:
        token = key_file(directory, str(conversation)).read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return token if TOKEN_RE.fullmatch(token) else None


def own_key() -> str | None:
    """The calling process's key: its conversation's file, when Claude Code named one."""
    return read_key(key_dir(), os.environ.get(CONVERSATION_ENV))


class KeyWriteError(Exception):
    """A key could not be written; the caller refuses the verb that needed it."""


class LeadKeys:
    """The `lead_keys` table and the key files, together. One lock: an issue and a revoke never interleave."""

    def __init__(self, db: RackDb, directory: Path, *, clock: Callable[[], float] = time.time) -> None:
        self.db = db
        self.directory = directory
        self._clock = clock

    # ── reading ─────────────────────────────────────────────────────────────────

    def identity_for(self, token: object) -> str | None:
        """The lead identity a presented key speaks for, or None (absent, malformed, rotated away, revoked)."""
        if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
            return None
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT identity FROM lead_keys WHERE digest = ? AND revoked_at IS NULL", (digest(token),)
            ).fetchone()
        return row["identity"] if row is not None else None

    def record(self, identity: str) -> dict | None:
        """The stored row for an identity: `conversation`, `generation`, `issued_at`, `revoked_at`, `why`."""
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT identity, conversation, generation, issued_at, revoked_at, why FROM lead_keys WHERE identity = ?",
                (identity,),
            ).fetchone()
        return dict(row) if row is not None else None

    # ── writing ─────────────────────────────────────────────────────────────────

    def issue(self, identity: str, conversation: str, why: str) -> int:
        """Bind a fresh key for `identity` to `conversation`, and return its generation.

        Rotates: the identity's earlier key stops working, and its earlier conversation's file goes. Any other
        identity bound to this conversation is revoked (one conversation, one key). The file is written before
        the row commits, so a key that verifies always has its file; a crash between the two leaves a file no
        digest matches, which the next issue overwrites."""
        if not conversation_ok(conversation):
            raise ValueError("a key is bound to a conversation id (a uuid)")
        token = secrets.token_urlsafe(TOKEN_BYTES)
        now = self._clock()
        with self.db.write() as conn:
            earlier = conn.execute("SELECT conversation, generation FROM lead_keys WHERE identity = ?", (identity,)).fetchone()
            self._write_file(conversation, token)
            conn.execute(
                "UPDATE lead_keys SET revoked_at = ?, why = ? WHERE conversation = ? AND identity != ? AND revoked_at IS NULL",
                (now, f"its conversation now holds another lead's key ({why})", conversation.lower(), identity),
            )
            generation = (earlier["generation"] if earlier is not None else 0) + 1
            conn.execute(
                "INSERT INTO lead_keys (identity, digest, conversation, generation, issued_at, revoked_at, why) "
                "VALUES (?, ?, ?, ?, ?, NULL, ?) ON CONFLICT(identity) DO UPDATE SET digest = excluded.digest, "
                "conversation = excluded.conversation, generation = excluded.generation, issued_at = excluded.issued_at, "
                "revoked_at = NULL, why = excluded.why",
                (identity, digest(token), conversation.lower(), generation, now, why),
            )
        if earlier is not None and earlier["conversation"] and earlier["conversation"] != conversation.lower():
            self._remove_file(earlier["conversation"])
        return generation

    def revoke(self, identity: str, why: str) -> bool:
        """The identity's key stops working and its file goes. False when it had no live key."""
        with self.db.write() as conn:
            row = conn.execute(
                "SELECT conversation FROM lead_keys WHERE identity = ? AND revoked_at IS NULL", (identity,)
            ).fetchone()
            if row is None:
                return False
            conn.execute("UPDATE lead_keys SET revoked_at = ?, why = ? WHERE identity = ?", (self._clock(), why, identity))
        if row["conversation"]:
            self._remove_file(row["conversation"])
        return True

    def _write_file(self, conversation: str, token: str) -> None:
        try:
            self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.directory.chmod(0o700)
            target = key_file(self.directory, conversation)
            scratch = target.with_suffix(f".{secrets.token_hex(4)}.tmp")
            fd = os.open(scratch, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            try:
                os.write(fd, f"{token}\n".encode("ascii"))
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(scratch, target)
        except OSError as err:
            raise KeyWriteError(f"could not write the lead's key file ({type(err).__name__})") from err

    def _remove_file(self, conversation: str) -> None:
        try:
            key_file(self.directory, conversation).unlink(missing_ok=True)
        except OSError:
            pass  # its digest is gone already: a stale file names nothing
