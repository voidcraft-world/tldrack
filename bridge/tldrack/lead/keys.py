"""A lead's key: what lets a LEAD verb act for a run, wherever the lead's conversation now runs.

WHY A KEY. A LEAD verb used to be authorized by the session its pane named: the bridge resolved `X-VC-Pane`
(or the `session` the CLI sent) to a live rack row and read the lead identity off its lineage stamp. That ties
the lead's authority to a tmux pane, and a lead's conversation does not stay in one. Claude resumes a
conversation in another host (a background host, a terminal, a restore into a new session), and there
`$TMUX` and `$TMUX_PANE` are unset: the resumed lead could not even read `lead status` for its own run, and
any process that could name the old pane could speak as the lead. So the authority is a credential instead,
bound to the lead's lineage, and the pane is only ever a hint.

WHAT IT IS. A random 256-bit token per lead identity. `rack.sqlite` keeps only its SHA-256 (the
`lead_keys` table, rack_db.py), with the conversation it was issued to (or none) and a generation that counts rotations. The
token itself lives in a file, 0600 inside a 0700 directory under the STATE role (`key_dir`): named by the
SHA-256 of the conversation id it was issued to (`key_file`), or, for a key issued with no conversation, of
the lineage id of the pane it was issued to (`slot_file`). Hashed, so the directory names neither. The state
role, because a key is something the bridge writes and could lose (a lost key is one rebind away), and
because the data role may be a directory the operator syncs or commits.

HOW THE LEAD FINDS IT. Claude Code puts its conversation id in every command it runs (`CONVERSATION_ENV`), and
that id survives a resume, in tmux or not (a park is the move that changes it: § A PARKED LEAD). The CLI reads the file that id names, else (in a pane, with no id)
the slot its pane's lineage names, and sends the token in `KEY_HEADER` on every LEAD verb (lead/cli.py). The
launch knows the conversation before the lead does: it starts Claude with `--session-id <uuid>` it minted,
writes the file first, then spawns. Codex assigns its own thread id. Its first LEAD call binds
`CODEX_THREAD_ID` through the same pane and hook proof as a rebind. RESUME revokes the old key before
launching Codex, even if the new thread never binds. A rebind answers with the token itself, and the CLI writes it into ITS
OWN directory: so a CLI whose state role differs from the bridge's still keeps what it was given.

WHEN IT CHANGES.
- Launch: Claude binds at launch and Codex on the first verified call.
- RESUME (a fresh lead wearing a run's identity) and `lead adopt` (a launched lead taking a run over): the
  run's identity is re-issued to the new conversation. The old conversation's file is deleted and its digest
  replaced, so a lead still running somewhere else (the case this exists for) loses its authority at once.
  One conversation holds one key: an adoption revokes the identity bound to that conversation before, which is
  how an adopter's own launch key goes. The key is issued BEFORE the pane is restamped with the run's identity:
  an adoption cut off between the two leaves a pane still wearing its own identity, which its CLI is told to
  rebind (`no_key`), and whose bind takes its own conversation back (`taken_over_from`).
- `lead end`: revoked, and its file deleted. A lead whose pane is still live gets a NEW key through a rebind,
  so it can start or adopt again, as before keys; its old conversation elsewhere stays locked out.
- `lead bind`, which the CLI runs by itself when a LEAD verb answers `no_key` from a pane (lead/service.py
  `verb_bind`; with no pane it is § A PARKED LEAD's). Two proofs, and the caller supplies neither:
  - the PANE comes only from `X-VC-Pane` resolved to a live row wearing a lead identity, never from a
    `session` in a body or a `?session=` query;
  - the CONVERSATION must be one that this same pane's own hook relay named earlier (`note_heard`, fed only
    by `/hook` calls whose session was resolved from their pane). A `?session=` hook proves nothing.
  So neither a body's session nor a `?session=` hook can take a live key, and a rotation on bind always lands
  on a conversation the pane's relay reported. A same-user process that forges `X-VC-Pane` on both the hook
  and the bind still can (§ WHAT IT IS NOT). A conversation that holds ANOTHER lead's live key is refused
  (`issue`), so a bind never hands one lead's conversation the other's token; a conversation rotated away,
  and every pane that is killed, stop being evidence.
- The operator's REKEY (`POST /lead/rekey`, behind the decision secret and a browser origin, like every
  operator decision: decision_secret.py): when that proof cannot be made (Claude names no conversation in the
  shell, the shell's id and the hooks' differ, the hooks are not installed), the operator authorizes that
  lead's PANE. Its next bind needs no conversation evidence, and until a key is bound a CLI that predates
  keys may act from that pane. The grant lasts 15 minutes at most (lead/service.py `REKEY_GRANT_SECONDS`),
  while the pane wears that identity, and goes sooner once a key is bound or the bridge restarts: an old CLI
  never binds, so the clock is what ends its pane-name authority. Every 403 that a rebind cannot fix names it.

A PARKED LEAD. Claude can move a lead's conversation out of its pane and into Claude's own background host
(agent_index.py § A PARKED CONVERSATION owns what that is and how it was measured). There the conversation has
a NEW id, so the file its key lives in no longer answers, and a shell with no pane: nothing to bind from, and
nothing the operator's REKEY reaches, since a grant is a pane's. Such a lead was locked out of its run until
someone passed its CLI the pane's name by hand. So a rebind that names no pane is read as a park:
- the PANE is the one Claude's own session index says parked that conversation, live and wearing a lead
  identity. The bridge reads both ends of the park itself; the caller supplies only the conversation id it is
  looked up by, which names a pane or names nothing;
- that record is the CONVERSATION's evidence too, in place of the relay's: a parked conversation's hooks name
  no pane, so `note_heard` never hears it.
The key rotates onto the parked conversation, as any rebind's does, so the pane's earlier conversation loses
it. The CLI tries this by itself whenever a shell with no pane is answered `no_key`. An index that shows no
park (an older Claude, a format that drifted) leaves what there was before: the operator's REKEY, and a call
that names the pane itself (`TMUX_PANE=<pane id> tldrack lead …`).

ROLES. A key authorizes the LEAD verbs (`LEAD_VERBS` below) for its identity's run and nothing else: worker
verbs stay on the worker's pane and lineage (a worker is spawned into tmux by the bridge and never moves),
and the operator's verbs (`OPERATOR_VERBS`) refuse any request that carries a key. Those refusals, and the one
for a key presented from another agent's pane, are labels: an agent can omit a header. What holds is that no
verb accepts a pane name as a lead's authority, and the operator's verbs need the decision secret.

GUARDS FOLLOW THE KEY. A lead outside tmux still sends its hooks; with no pane they resolve to nothing. The
bridge then resolves such a hook to the lead whose LIVE key was issued to the conversation the hook names
(`identity_of_conversation`), for the lead's guards only (no Edit, its role restated): that path grants
nothing and writes nothing. A parked lead that has not bound yet holds no key on its new conversation, so its
guards find it by its park instead (§ A PARKED LEAD), on the same terms.

WHAT IT IS NOT. Every agent on the rack runs as the operator's user, so a process that reads this account's
files can read a key, as it can read rack.sqlite (decision_secret.py owns that caveat), `X-VC-Pane` is a
header like any other, and Claude's session index is this account's own files. The key closes the accidents and the cheap claims: a pane name, a reused session name,
a lead in a pane it no longer runs in, an old lead after adoption, a hook record posted under a session's
name. It is never written into a prompt, a status, `/lead/state`, an error or a log line; the one answer that
carries it is a granted rebind's, which travels to the pane that asked, over loopback. The tests check each.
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
CODEX_CONVERSATION_ENV = "CODEX_THREAD_ID"
KEY_DIR_NAME = "lead-keys"
TOKEN_BYTES = 32
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}")
CONVERSATION_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
#: The `code` of a 403 that a rebind may fix: the CLI binds and asks once more (lead/cli.py `lead_call`).
NO_KEY = "no_key"

#: Who may call which `POST /lead/<verb>` (lead/service.py `LEAD_VERBS` is every verb; this splits them).
LEAD_VERBS = frozenset(
    {
        "status",
        "advance",
        "shadow",
        "whoami",
        "wait",
        "start",
        "step",
        "spawn",
        "tell",
        "receipt",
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
        "base",
        "scope",
        "hold",
        "resume",
    }
)
WORKER_VERBS = frozenset({"brief", "ask", "progress", "ready", "report", "lesson"})
OPERATOR_VERBS = frozenset({"launch", "models", "merge-mode", "ceiling", "rekey"})
#: The rebind: from the lead's own pane, never with a key (it is how a key is got).
BIND_VERB = "bind"


def key_dir() -> Path:
    """Where key files live: the bridge writes here, the CLI reads and writes here, both through this one
    function. Each resolves its own state role; a rebind's answer covers a CLI whose role differs."""
    return paths.state_dir(create=False) / KEY_DIR_NAME


def conversation_ok(value: object) -> bool:
    return isinstance(value, str) and CONVERSATION_RE.fullmatch(value) is not None


def new_conversation() -> str:
    """A conversation id for a launch to start Claude with (`--session-id`)."""
    return str(uuid.uuid4())


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _hashed(directory: Path, prefix: str, value: str) -> Path:
    return directory / f"{prefix}{hashlib.sha256(value.lower().encode()).hexdigest()}.key"


def key_file(directory: Path, conversation: str) -> Path:
    """The file a conversation's key lives in. Named by a hash, so the directory names no conversation."""
    return _hashed(directory, "", conversation)


def slot_file(directory: Path, lineage: str) -> Path:
    """The file a key issued with no conversation lives in, named by the pane's lineage id (hashed)."""
    return _hashed(directory, "l-", lineage)


def _read(path: Path) -> str | None:
    try:
        token = path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return token if TOKEN_RE.fullmatch(token) else None


def read_key(directory: Path, conversation: object) -> str | None:
    """The key left for this conversation, or None. Never raises."""
    return _read(key_file(directory, str(conversation))) if conversation_ok(conversation) else None


def read_slot(directory: Path, lineage: object) -> str | None:
    """The key left for this pane lineage, or None. Never raises."""
    return _read(slot_file(directory, lineage)) if isinstance(lineage, str) and lineage else None


def own_conversation() -> str | None:
    """The thread named by the CLI in this shell. A tmux server can carry a stale Claude id into Codex."""
    value = os.environ.get(CODEX_CONVERSATION_ENV) or os.environ.get(CONVERSATION_ENV)
    return value if conversation_ok(value) else None


def own_key(lineage: str | None = None) -> str | None:
    """The calling process's key: its conversation's file when the CLI names one, else its pane's slot."""
    directory = key_dir()
    return read_key(directory, own_conversation()) or read_slot(directory, lineage)


def write_key(path: Path, token: str) -> None:
    """Write a key file atomically, 0600 in a 0700 directory. Raises KeyWriteError."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.parent.chmod(0o700)
        scratch = path.with_suffix(f".{secrets.token_hex(4)}.tmp")
        fd = os.open(scratch, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            os.write(fd, f"{token}\n".encode("ascii"))
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(scratch, path)
    except OSError as err:
        raise KeyWriteError(f"could not write the lead's key file ({type(err).__name__})") from err


class KeyWriteError(Exception):
    """A key could not be written; the caller refuses the verb that needed it."""


#: Why a key was issued by `lead adopt` (`taken_over_from` reads it).
ADOPTED = "adopt"


class KeyHeldError(Exception):
    """The conversation holds another identity's live key, and this issue may not take it (`issue`)."""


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

    def identity_of_conversation(self, conversation: object) -> str | None:
        """The lead identity whose LIVE key was issued to this conversation, or None (§ GUARDS FOLLOW THE KEY)."""
        if not conversation_ok(conversation):
            return None
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT identity FROM lead_keys WHERE conversation = ? AND revoked_at IS NULL", (str(conversation).lower(),)
            ).fetchone()
        return row["identity"] if row is not None else None

    def taken_over_from(self, conversation: object) -> str | None:
        """The identity whose key on this conversation an ADOPTION took over, while the adopted key still holds
        it: the adopter's own launch identity. lead/service.py `verb_adopt` restamps the pane only after that
        issue, so a pane that still wears this identity is an adoption that never finished (a crash, a failed
        restamp), and its bind may take its own conversation back (`verb_bind`)."""
        if not conversation_ok(conversation):
            return None
        named = str(conversation).lower()
        with self.db.read() as conn:
            holder = conn.execute(
                "SELECT identity, issued_at, why FROM lead_keys WHERE conversation = ? AND revoked_at IS NULL", (named,)
            ).fetchone()
            if holder is None or holder["why"] != ADOPTED:
                return None
            prior = conn.execute(
                "SELECT identity FROM lead_keys WHERE conversation = ? AND identity != ? AND revoked_at = ?",
                (named, holder["identity"], holder["issued_at"]),
            ).fetchone()
        return prior["identity"] if prior is not None else None

    def record(self, identity: str) -> dict | None:
        """The stored row for an identity: `conversation`, `generation`, `issued_at`, `revoked_at`, `why`."""
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT identity, conversation, generation, issued_at, revoked_at, why FROM lead_keys WHERE identity = ?",
                (identity,),
            ).fetchone()
        return dict(row) if row is not None else None

    # ── writing ─────────────────────────────────────────────────────────────────

    def issue(
        self, identity: str, conversation: str | None, why: str, *, slot: str | None = None, take_over: bool = False
    ) -> tuple[int, str]:
        """Bind a fresh key for `identity`, and return (its generation, the token). The token goes nowhere but
        the file and the caller: a launch, RESUME or adopt hands it to no one; a rebind answers with it.

        Bound to `conversation` (its file is written), or, with none, to the pane lineage `slot` (that file).
        Rotates: the identity's earlier key stops working, and its earlier file goes unless another live key
        has since been issued to that conversation. One conversation holds one key: when another identity's
        live key is bound to this conversation, only `take_over` (an adoption, whose adopter's own launch key
        goes) revokes it; any other issue raises `KeyHeldError` and changes nothing, so a rebind can never move
        one lead's conversation file onto another lead's token. The file is written before the row commits, so
        a key that verifies always has its file; a crash between the two leaves a file no digest matches, which
        the next issue overwrites."""
        if conversation is not None and not conversation_ok(conversation):
            raise ValueError("a key is bound to a conversation id (a uuid)")
        if conversation is None and not slot:
            raise ValueError("a key with no conversation is bound to a pane's lineage")
        bound = conversation.lower() if conversation else None
        token = secrets.token_urlsafe(TOKEN_BYTES)
        now = self._clock()
        with self.db.write() as conn:
            earlier = conn.execute("SELECT conversation, generation FROM lead_keys WHERE identity = ?", (identity,)).fetchone()
            if bound and not take_over and self._held(conn, bound, identity):
                raise KeyHeldError("that conversation holds another lead's live key")
            write_key(key_file(self.directory, bound) if bound else slot_file(self.directory, str(slot)), token)
            if bound:
                conn.execute(
                    "UPDATE lead_keys SET revoked_at = ?, why = ? WHERE conversation = ? AND identity != ? AND revoked_at IS NULL",
                    (now, f"its conversation now holds another lead's key ({why})", bound, identity),
                )
            generation = (earlier["generation"] if earlier is not None else 0) + 1
            conn.execute(
                "INSERT INTO lead_keys (identity, digest, conversation, generation, issued_at, revoked_at, why) "
                "VALUES (?, ?, ?, ?, ?, NULL, ?) ON CONFLICT(identity) DO UPDATE SET digest = excluded.digest, "
                "conversation = excluded.conversation, generation = excluded.generation, issued_at = excluded.issued_at, "
                "revoked_at = NULL, why = excluded.why",
                (identity, digest(token), bound, generation, now, why),
            )
            old = earlier["conversation"] if earlier is not None else None
            stale = old if old and old != bound and not self._held(conn, old, identity) else None
        if stale:
            self._remove_file(stale)
        return generation, token

    def revoke(self, identity: str, why: str) -> bool:
        """The identity's key stops working and its file goes. False when it had no live key."""
        with self.db.write() as conn:
            row = conn.execute(
                "SELECT conversation FROM lead_keys WHERE identity = ? AND revoked_at IS NULL", (identity,)
            ).fetchone()
            if row is None:
                return False
            conn.execute("UPDATE lead_keys SET revoked_at = ?, why = ? WHERE identity = ?", (self._clock(), why, identity))
            stale = row["conversation"] if row["conversation"] and not self._held(conn, row["conversation"], identity) else None
        if stale:
            self._remove_file(stale)
        return True

    @staticmethod
    def _held(conn, conversation: str, identity: str) -> bool:
        """Does another identity hold a live key on this conversation? Then its file is that key's, not ours."""
        return (
            conn.execute(
                "SELECT 1 FROM lead_keys WHERE conversation = ? AND identity != ? AND revoked_at IS NULL",
                (conversation, identity),
            ).fetchone()
            is not None
        )

    def _remove_file(self, conversation: str) -> None:
        try:
            key_file(self.directory, conversation).unlink(missing_ok=True)
        except OSError:
            pass  # its digest is gone already: a stale file names nothing
