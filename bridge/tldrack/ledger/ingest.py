"""`tldrack ledger ingest`: find every conversation file and side ledger, archive what is new,
re-fold what changed, and say what the ledger holds. Why the ledger exists: `ledger/__init__.py`.

── WHAT COUNTS AS A SOURCE ─────────────────────────────────────────────────────
Every launch profile's root (`profiles.load_profiles`): a Claude account's `projects/`, Codex's
`sessions/` and `archived_sessions/`. A `~/.claude*` folder with a `projects/` that no profile names
is ingested too, under its folder name — an account used once by hand still held conversations.
Two profiles on one real folder are walked once. Symlinks are never followed: one Claude scratchpad
links back into the repo, and following it walked the same files under several names (a naive
walk reported many times the real size of the transcripts).

── A NEW FILE ──────────────────────────────────────────────────────────────────
A conversation file BORN less than `SETTLE_SECONDS` ago is left for a later pass: not archived, not
folded, not even given a row (it is still `seen`, so nothing is marked gone). From then on every pass
reads it as before, however busy it is: the wait is counted from birth, never from the last write, so
a conversation written every minute for hours is read on every pass like any other. Why: a program
that runs a turn and deletes its files inside that window (scripts/drift.py, which promises to keep
nothing of its turn) is never archived, where an archive would outlive the file and keep it for good.
That holds by construction while such a program's whole turn, from before the file is born to its
removal, fits inside the window, which is that program's to check against this constant. The cost is
that a new conversation reaches the ledger up to `SETTLE_SECONDS` later, once.
A file's birth is `st_birthtime`, where the platform records one (macOS and the BSDs; an append never
moves it). Python's `os.stat` has none on Linux, and there a new file is read at once, as before this
rule: no stored state stands in for it, and drift.py refuses to run where the ingest reads no birth
(`settle_refusal`). The age is the wall clock against that birth, never the injected `now` (the
ledger's own stamps); a file born in the future reads as new. Side ledgers are the bridge's own files
and are not held.

── PER FILE ────────────────────────────────────────────────────────────────────
Unchanged size + mtime, and an archive that covers them → nothing. A transcript that grew → its new lines go to the archive
(`archive.append_lines`) and the WHOLE file is re-folded into its rows (one transaction per file;
re-deriving whole is what keeps a turn that spans two runs correct). A file that is gone keeps its
rows and archive and gets `gone_at` — that is the reaper, and outliving it is the point.
An unchanged transcript whose archive is SHORT of it is offered to the archive again on every pass: a
finished conversation never changes, so skipping it on size and mtime alone left what an earlier run
missed to the reaper (`append_lines` once stopped at the first 32 MB of a backlog). When all that is
missing is a last line with no newline, nothing is appended and nothing is folded again.

── THE ARCHIVE'S COMMIT POINT ──────────────────────────────────────────────────
A file is two steps, each its own commit, in this order: the ARCHIVE step appends the new lines to
the archive file and then commits the row columns that measure it (`archived_bytes`, `archive_size`,
`head_hash`, `archive_generation`); the FOLD step writes the rows and stamps `size`, `mtime_ns` and
`last_ingest`, which say the file is done. The commit is the truth: frames on disk past
`archive_size` were written by a run that died before its commit (a kill, a power cut, a raise the
old ingest did not catch), and the next run cuts them off (`archive.cut_back`) before it appends the
same source bytes again. So a crash between an append and its commit leaves only that unmeasured
tail, and a crash between the two commits leaves an archive that is current and a file that is
folded again next tick. A REWRITE commits its rotation before the new archive gets a byte: the old
archive, unmeasured tail included, is kept whole as a generation, never cut and never rotated twice.
The archive is the one copy that outlives the reaper, so a cut needs a POSITIVE committed length: a
row at `archive_size` 0 over an archive that holds bytes means this index never measured it (it was
lost or restored while `raw/` stayed), and that archive is kept whole as a generation too, under the
first free name (`archive.rotate_generation` never writes over one).

── A REWRITE ───────────────────────────────────────────────────────────────────
A file is rewritten when it shrank below what was read, or no longer begins with the bytes already
read: its head is hashed over min(`archive.HEAD_BYTES`, the bytes read), stored with them, and
compared over that same length. Over the file's size NOW, every growth of a file under 4 KiB read
as a rewrite and archived its first lines again as one more generation.

── ONE FILE'S FAILURE ──────────────────────────────────────────────────────────
Each loop has ONE catch site, and it takes any exception: a fold or a reader that raises on one
file's content is that file's `error` (`record_failure`), the pass goes on to every other file and
the side ledgers, and the run gets `finished_at`. Before this, anything but the few named types left
`ingest()` itself, every tick, and the lines appended before the raise were appended again each tick.
A failure of the file's content after its archive step waits for the file's next change; a failure
of the machine (`TRANSIENT_FAILURES`), or any failure before the archive step, is tried next tick. Only `Exception`: a kill or Ctrl-C still stops the run.

── ONE AT A TIME ───────────────────────────────────────────────────────────────
An `flock` on `.ingest.lock` makes a second ingest (the bridge's timer and a hand-run CLI) answer
"already running" instead of racing it. The running one writes `ingest-progress.json`.
"""

from __future__ import annotations

import fcntl
import json
import os
import sqlite3
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tldrack.ledger import archive
from tldrack.ledger.claude_fold import fold_claude
from tldrack.ledger.codex_fold import fold_codex
from tldrack.ledger.fold import Fold
from tldrack.ledger.laya_links import link_laya_decisions
from tldrack.ledger.relay import mark_relayed_prompts
from tldrack.ledger.side_ledgers import SideLedger, fold_session_costs, parse_row, side_ledgers
from tldrack.session_costs import resolve_costs_path
from tldrack.ledger.store import LOCK_NAME, PROGRESS_NAME, RAW_DIRNAME, connect, ensure_private_dir

#: Claude Code's default `cleanupPeriodDays`.
DEFAULT_REAPER_DAYS = 30
#: A transcript this close to its account's reaper and not fully archived is AT RISK.
AT_RISK_MARGIN_DAYS = 5
SKIP_NAMES = frozenset({".DS_Store"})
#: A conversation file born less than this long ago is left for a later pass (§ A NEW FILE).
SETTLE_SECONDS = 15 * 60
PROGRESS_EVERY = 25

Log = Callable[[str], None]


@dataclass(frozen=True)
class Root:
    source: str  # claude | codex
    profile: str
    base: Path  # the account's config dir
    subdirs: tuple[str, ...]


class AlreadyRunning(RuntimeError):
    pass


# ── discovery ──────────────────────────────────────────────────────────────────


def discover_roots(profiles: list[tuple[str, str, str | None]], home: Path) -> list[Root]:
    """`profiles` is `[(id, kind, config_dir)]`. Pure apart from `is_dir`/`realpath`."""
    roots: list[Root] = []
    seen: set[str] = set()

    def add(source: str, profile: str, base: Path, subdirs: tuple[str, ...]) -> None:
        if not any((base / d).is_dir() for d in subdirs):
            return
        real = os.path.realpath(base)
        if real in seen:
            return
        seen.add(real)
        roots.append(Root(source, profile, base, subdirs))

    for profile_id, kind, config_dir in profiles:
        if kind == "claude" and config_dir:
            add("claude", profile_id, Path(config_dir), ("projects",))
        elif kind == "codex" and config_dir:
            add("codex", profile_id, Path(config_dir), ("sessions", "archived_sessions"))
    try:
        extra = sorted(p for p in home.glob(".claude*") if p.is_dir())
    except OSError:
        extra = []
    for directory in extra:
        add("claude", directory.name.lstrip("."), directory, ("projects",))
    codex_default = home / ".codex"
    if codex_default.is_dir():
        add("codex", "codex", codex_default, ("sessions", "archived_sessions"))
    return roots


def load_roots() -> list[Root]:
    from tldrack.profiles import load_profiles

    registry = load_profiles()
    profiles = []
    for profile_id in registry.ids():
        profile = registry.get(profile_id)
        if profile is not None:
            profiles.append((profile.id, profile.kind, profile.config_dir))
    return discover_roots(profiles, Path.home())


def walk_root(root: Root) -> Iterator[tuple[Path, str, str]]:
    """(path, rel to the account dir, role) for every regular file under the root's subdirs."""
    for sub in root.subdirs:
        top = root.base / sub
        for dirpath, dirnames, filenames in os.walk(top, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if not os.path.islink(os.path.join(dirpath, d)))
            for name in sorted(filenames):
                if name in SKIP_NAMES or name.endswith(".tmp"):
                    continue
                path = Path(dirpath) / name
                if path.is_symlink():
                    continue
                rel = str(path.relative_to(root.base))
                yield path, rel, role_of(root.source, rel)


def role_of(source: str, rel: str) -> str:
    parts = rel.replace("\\", "/").split("/")
    if not parts[-1].endswith(".jsonl") or "tool-results" in parts:
        return "sidecar"
    if source == "codex" and not parts[-1].startswith("rollout-"):
        return "sidecar"
    return "transcript"


def birth_time(st: os.stat_result) -> float | None:
    """When the file was created, where the platform records it; None where it does not (§ A NEW FILE)."""
    born = getattr(st, "st_birthtime", None)
    return float(born) if isinstance(born, (int, float)) and born > 0 else None


def settling(path: Path, settle_seconds: float, clock: Callable[[], float] = time.time) -> bool:
    """Whether `path` was born less than `settle_seconds` ago (§ A NEW FILE). 0 turns it off; a file with no
    readable birth is never held."""
    if settle_seconds <= 0:
        return False
    born = birth_time(path.stat())
    return born is not None and clock() - born < settle_seconds


def reaper_days(config_dir: Path) -> int:
    """The account's `cleanupPeriodDays`, else Claude's default."""
    try:
        settings = json.loads((config_dir / "settings.json").read_text())
        value = settings.get("cleanupPeriodDays")
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
    except (OSError, ValueError, AttributeError):
        pass
    return DEFAULT_REAPER_DAYS


# ── one file ───────────────────────────────────────────────────────────────────


def _file_row(conn: sqlite3.Connection, path: Path) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM files WHERE path = ?", (str(path),)).fetchone()


def _upsert_file(conn: sqlite3.Connection, path: Path, source: str, profile: str | None, role: str, now: float) -> sqlite3.Row:
    conn.execute(
        "INSERT OR IGNORE INTO files (path, source, profile, role, first_seen) VALUES (?, ?, ?, ?, ?)",
        (str(path), source, profile, role, now),
    )
    conn.execute("UPDATE files SET gone_at = NULL WHERE path = ? AND gone_at IS NOT NULL", (str(path),))
    row = _file_row(conn, path)
    assert row is not None
    return row


def _meta_for(path: Path) -> dict | None:
    sidecar = path.with_name(path.name[: -len(".jsonl")] + ".meta.json")
    try:
        data = json.loads(sidecar.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _read_lines(path: Path) -> Iterator[bytes]:
    with path.open("rb") as handle:
        yield from handle


def fold_file(source: str, path: Path) -> Fold:
    if source == "codex":
        return fold_codex(_read_lines(path))
    return fold_claude(_read_lines(path), path=str(path), meta=_meta_for(path))


SESSION_COLUMNS = (
    "source",
    "profile",
    "session_id",
    "kind",
    "parent_session_id",
    "agent_id",
    "agent_name",
    "cwd",
    "git_branch",
    "model",
    "cli_version",
    "title",
    "first_prompt",
    "pr_url",
    "started_at",
    "ended_at",
    "turns",
    "human_turns",
    "human_events",
    "tool_calls",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "cost_usd",
    "compactions",
)
EVENT_COLUMNS = (
    "ts",
    "actor",
    "kind",
    "decision",
    "turn_idx",
    "tool",
    "summary",
    "text",
    "scope",
    "latency_s",
    "context",
    "data",
)
TOOL_COLUMNS = (
    "seq",
    "ts",
    "turn_idx",
    "tool",
    "pattern",
    "summary",
    "decision",
    "decision_source",
    "reason_type",
    "denial_kind",
    "is_error",
)


def write_fold(conn: sqlite3.Connection, file_id: int, profile: str | None, fold: Fold) -> None:
    for table in ("messages", "events", "tool_calls", "turns"):
        conn.execute(f"DELETE FROM {table} WHERE file_id = ?", (file_id,))
    session = dict(fold.session)
    session["profile"] = profile
    values = [session.get(c) for c in SESSION_COLUMNS]
    for i, column in enumerate(SESSION_COLUMNS):
        if column in (
            "turns",
            "human_turns",
            "human_events",
            "tool_calls",
            "input_tokens",
            "output_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
            "compactions",
        ):
            values[i] = int(values[i] or 0)
    conn.execute(
        f"INSERT OR REPLACE INTO sessions (file_id, {', '.join(SESSION_COLUMNS)}) "
        f"VALUES (?, {', '.join('?' for _ in SESSION_COLUMNS)})",
        (file_id, *values),
    )
    conn.executemany(
        "INSERT INTO turns (file_id, idx, origin, prompt_ts, end_ts, tool_calls, interrupted, closing_text, "
        "turn_id, ended) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                file_id,
                t.idx,
                t.origin,
                t.prompt_ts,
                t.end_ts,
                t.tool_calls,
                int(t.interrupted),
                t.closing_text or None,
                t.turn_id,
                int(t.ended),
            )
            for t in fold.turns
        ],
    )
    conn.executemany(
        "INSERT INTO messages (file_id, seq, ts, role, turn_idx, text) VALUES (?, ?, ?, ?, ?, ?)",
        [(file_id, m["seq"], m["ts"], m["role"], m["turn_idx"], m["text"]) for m in fold.messages],
    )
    conn.executemany(
        f"INSERT INTO events (file_id, {', '.join(EVENT_COLUMNS)}) VALUES (?, {', '.join('?' for _ in EVENT_COLUMNS)})",
        [(file_id, *[e.get(c) for c in EVENT_COLUMNS]) for e in fold.events],
    )
    conn.executemany(
        f"INSERT INTO tool_calls (file_id, {', '.join(TOOL_COLUMNS)}) VALUES (?, {', '.join('?' for _ in TOOL_COLUMNS)})",
        [(file_id, *[c.get(k) for k in TOOL_COLUMNS]) for c in fold.tool_calls],
    )


#: Failures of the machine, not of a file's content: the disk, the filesystem, a locked or busy database.
TRANSIENT_FAILURES = (OSError, sqlite3.OperationalError)


@dataclass(frozen=True)
class Archived:
    """A changed file whose archive step is committed: what its fold step stamps it with."""

    file_id: int
    size: int
    mtime_ns: int
    appended: int


def _same_head(path: Path, head: str | None, covered: int) -> bool:
    """Whether the file still begins with the bytes already read from it (owned by § A REWRITE)."""
    return head is None or archive.head_hash(path, covered) == head


def ingest_conversation_file(
    conn: sqlite3.Connection, raw_root: Path, root: Root, path: Path, rel: str, role: str, now: float
) -> Archived | None:
    """The archive step for one file: None when there is nothing new to keep (§ PER FILE), else the new bytes are
    in its archive and the row columns that measure the archive are COMMITTED (§ THE ARCHIVE'S COMMIT POINT)."""
    st = path.stat()
    row = _upsert_file(conn, path, root.source, root.profile, role, now)
    unchanged = row["size"] == st.st_size and row["mtime_ns"] == st.st_mtime_ns and row["last_ingest"] is not None
    if unchanged and (role != "transcript" or row["archived_bytes"] >= st.st_size):
        return None
    dest = archive.archive_path_for(raw_root, root.source, root.profile, rel)
    generation, archived = row["archive_generation"], row["archived_bytes"]
    if role != "transcript":
        appended = archive.replace_whole(path, dest)
        archived = appended
    else:
        rewritten = st.st_size < archived or not _same_head(path, row["head_hash"], min(archive.HEAD_BYTES, archived))
        unmeasured = row["archive_size"] <= 0 and archive.archive_bytes(dest) > 0
        if rewritten or unmeasured:
            # Rewritten, or an archive this index never measured (§ THE ARCHIVE'S COMMIT POINT): the archive, with
            # any frames no commit measured, becomes a generation whole, and that is committed before the new
            # archive gets a byte, so a crash after this rotates nothing twice.
            generation = archive.rotate_generation(dest, generation + 1)
            archived = 0
            conn.execute(
                "UPDATE files SET archive_generation = ?, archived_bytes = 0, archive_size = 0 WHERE id = ?",
                (generation, row["id"]),
            )
            conn.commit()
        else:
            # Frames past `archive_size` were written by a run that died before its commit: the same source
            # bytes are appended again below, so they go first.
            archive.cut_back(dest, row["archive_size"])
        appended = archive.append_lines(path, dest, archived, st.st_size)
        archived += appended
    conn.execute(
        "UPDATE files SET head_hash = ?, archive_path = ?, archived_bytes = ?, archive_size = ?, archive_generation = ? "
        "WHERE id = ?",
        (
            archive.head_hash(path, min(archive.HEAD_BYTES, archived)) if archived else None,
            str(dest),
            archived,
            dest.stat().st_size if dest.exists() else 0,
            generation,
            row["id"],
        ),
    )
    conn.commit()
    if unchanged and not appended:
        return None
    return Archived(row["id"], st.st_size, st.st_mtime_ns, appended)


def fold_conversation_file(conn: sqlite3.Connection, root: Root, path: Path, role: str, done: Archived, now: float) -> None:
    """The fold step: re-fold a transcript whole into its rows, and stamp the size and mtime that mark the file
    done. The caller commits, so a fold that raises leaves the previous rows as they were."""
    if role == "transcript":
        write_fold(conn, done.file_id, root.profile, fold_file(root.source, path))
    conn.execute(
        "UPDATE files SET size = ?, mtime_ns = ?, read_bytes = ?, last_ingest = ?, error = NULL WHERE id = ?",
        (done.size, done.mtime_ns, done.size if role == "transcript" else 0, now, done.file_id),
    )


def record_failure(
    conn: sqlite3.Connection,
    path: Path,
    source: str,
    profile: str | None,
    role: str,
    exc: BaseException,
    now: float,
    *,
    done: Archived | None,
) -> None:
    """One file's failure, as that file's own error (§ ONE FILE'S FAILURE). A failure of the file's CONTENT after
    a committed archive step stamps the size and mtime it failed at, so it is tried again when it changes, not
    every tick; anything else (`TRANSIENT_FAILURES`, or a failure before the archive step) is left to the next
    tick, because a finished transcript never changes again and would stay unfolded."""
    _upsert_file(conn, path, source, profile, role, now)
    error = f"{type(exc).__name__}: {exc}"[:300]
    if done is None or isinstance(exc, TRANSIENT_FAILURES):
        conn.execute("UPDATE files SET error = ? WHERE path = ?", (error, str(path)))
    else:
        conn.execute(
            "UPDATE files SET size = ?, mtime_ns = ?, last_ingest = ?, error = ? WHERE id = ?",
            (done.size, done.mtime_ns, now, error, done.file_id),
        )
    conn.commit()


def ingest_side_ledger(conn: sqlite3.Connection, ledger: SideLedger, now: float) -> tuple[bool, int, int]:
    """Read the rows appended since the last run (from 0 after a rotation). Returns (changed, bytes, rows)."""
    path = ledger.path
    st = path.stat()
    row = _upsert_file(conn, path, "bridge", ledger.source, "side_ledger", now)
    if row["size"] == st.st_size and row["mtime_ns"] == st.st_mtime_ns and row["last_ingest"] is not None:
        return False, 0, 0
    start = row["read_bytes"]
    if st.st_size < start or not _same_head(path, row["head_hash"], min(archive.HEAD_BYTES, start)):
        start = 0  # rotated or rewritten: re-read, the UNIQUE key drops what is already in
    inserted = 0
    consumed = start
    with path.open("rb") as handle:
        handle.seek(start)
        batch = []
        for line in handle:
            if not line.endswith(b"\n"):
                break  # the writer is mid-line; the next run starts here
            consumed += len(line)
            parsed = parse_row(ledger.source, line)
            if parsed is not None:
                batch.append((ledger.source, *parsed))
        if batch:
            before = conn.total_changes
            conn.executemany(
                "INSERT OR IGNORE INTO bridge_rows (source, row_key, ts, session, kind, data) VALUES (?, ?, ?, ?, ?, ?)", batch
            )
            inserted = conn.total_changes - before
    head = archive.head_hash(path, min(archive.HEAD_BYTES, consumed)) if consumed else None
    conn.execute(
        "UPDATE files SET size = ?, mtime_ns = ?, head_hash = ?, read_bytes = ?, last_ingest = ?, error = NULL WHERE id = ?",
        (st.st_size, st.st_mtime_ns, head, consumed, now, row["id"]),
    )
    return True, consumed - start, inserted


# ── the run ────────────────────────────────────────────────────────────────────


class IngestLock:
    def __init__(self, root_dir: Path) -> None:
        self.path = root_dir / LOCK_NAME
        self._fd: int | None = None

    def __enter__(self) -> IngestLock:
        self._fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            os.close(self._fd)
            self._fd = None
            raise AlreadyRunning(str(self.path)) from exc
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._fd is not None:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
            os.close(self._fd)
            self._fd = None


def is_running(root_dir: Path) -> bool:
    try:
        with IngestLock(root_dir):
            return False
    except AlreadyRunning:
        return True
    except OSError:
        return False


def _write_progress(root_dir: Path, progress: dict) -> None:
    tmp = root_dir / (PROGRESS_NAME + ".tmp")
    try:
        tmp.write_text(json.dumps(progress))
        tmp.chmod(0o600)
        tmp.replace(root_dir / PROGRESS_NAME)
    except OSError:
        pass


def ingest(
    root_dir: Path,
    *,
    roots: list[Root] | None = None,
    side: list[SideLedger] | None = None,
    only: str | None = None,
    now: Callable[[], float] = time.time,
    log: Log | None = None,
    settle_seconds: float | None = None,
    costs: Path | None = None,
) -> dict[str, Any]:
    """One full pass. `only` limits it to `claude`, `codex` or `bridge`. `settle_seconds` defaults to
    `SETTLE_SECONDS`, read at the call. `costs` is the cost store's file (`session_costs.py`; default its
    own path), folded with the side ledgers. Raises AlreadyRunning."""
    say = log or (lambda _msg: None)
    settle = SETTLE_SECONDS if settle_seconds is None else settle_seconds
    ensure_private_dir(root_dir)
    raw_root = root_dir / RAW_DIRNAME
    ensure_private_dir(raw_root)
    with IngestLock(root_dir):
        roots = load_roots() if roots is None else roots
        if side is None:
            side = side_ledgers(
                [(r.profile, r.base) for r in roots if r.source == "claude"],
                [(r.profile, r.base) for r in roots if r.source == "codex"],
            )
        conn = connect(root_dir)
        started = now()
        # A stopped pass may have committed the files before marking their relayed prompts.
        previous = conn.execute("SELECT finished_at FROM ingest_runs ORDER BY id DESC LIMIT 1").fetchone()
        # `note` names a partial run's scope: a full run is what last walked EVERY transcript.
        run_id = conn.execute(
            "INSERT INTO ingest_runs (started_at, note) VALUES (?, ?)", (started, f"only:{only}" if only else None)
        ).lastrowid
        conn.commit()
        totals = {
            "files_seen": 0,
            "files_changed": 0,
            "files_settling": 0,
            "bytes_read": 0,
            "bytes_archived": 0,
            "errors": 0,
            "rows_inserted": 0,
        }
        seen: set[str] = set()
        progress = {
            "run_id": run_id,
            "started_at": started,
            "files_seen": 0,
            "files_changed": 0,
            "current": None,
            "pid": os.getpid(),
        }
        try:
            for root in roots:
                if only and only != root.source:
                    continue
                say(f"ledger · {root.source}/{root.profile} ← {root.base}")
                for path, rel, role in walk_root(root):
                    seen.add(str(path))
                    totals["files_seen"] += 1
                    done = None
                    try:
                        if settling(path, settle):
                            totals["files_settling"] += 1
                            continue
                        done = ingest_conversation_file(conn, raw_root, root, path, rel, role, now())
                        if done is not None:
                            fold_conversation_file(conn, root, path, role, done, now())
                            conn.commit()
                    except Exception as exc:  # any kind: one file's failure is its own (§ ONE FILE'S FAILURE)
                        conn.rollback()
                        totals["errors"] += 1
                        record_failure(conn, path, root.source, root.profile, role, exc, now(), done=done)
                        say(f"ledger · ! {path}: {type(exc).__name__}: {exc}")
                        continue
                    if done is not None:
                        totals["files_changed"] += 1
                        totals["bytes_read"] += done.size
                        totals["bytes_archived"] += done.appended
                    if totals["files_seen"] % PROGRESS_EVERY == 0:
                        progress.update(
                            files_seen=totals["files_seen"],
                            files_changed=totals["files_changed"],
                            current=f"{root.source}/{root.profile}",
                        )
                        _write_progress(root_dir, progress)
            if not only or only == "bridge":
                for ledger in side:
                    seen.add(str(ledger.path))
                    try:
                        changed, read, inserted = ingest_side_ledger(conn, ledger, now())
                        conn.commit()
                    except Exception as exc:  # any kind: one file's failure is its own (§ ONE FILE'S FAILURE)
                        conn.rollback()
                        totals["errors"] += 1
                        record_failure(conn, ledger.path, "bridge", ledger.source, "side_ledger", exc, now(), done=None)
                        say(f"ledger · ! {ledger.path}: {type(exc).__name__}: {exc}")
                        continue
                    if changed:
                        totals["files_changed"] += 1
                        totals["bytes_read"] += read
                        totals["rows_inserted"] += inserted
                # Not a log: each conversation's latest total, updated in place (side_ledgers.py).
                try:
                    totals["cost_rows"] = fold_session_costs(conn, costs if costs is not None else resolve_costs_path())
                    conn.commit()
                except sqlite3.DatabaseError as exc:
                    conn.rollback()
                    totals["errors"] += 1
                    say(f"ledger · ! session costs: {type(exc).__name__}: {exc}")
            if totals["files_changed"] or (previous is not None and previous[0] is None):
                totals["relayed"] = mark_relayed_prompts(conn)
                conn.commit()
            if not only or only == "bridge":
                # Every pass, not only a changed one: an unmatched verdict is retried (laya_links.py owns why).
                try:
                    walked = (
                        started
                        if not only
                        else conn.execute(
                            "SELECT max(started_at) FROM ingest_runs WHERE finished_at IS NOT NULL AND note IS NULL"
                        ).fetchone()[0]
                    )
                    totals["laya_links"] = link_laya_decisions(conn, now(), settled_before=walked or 0.0)
                    conn.commit()
                except sqlite3.DatabaseError as exc:
                    conn.rollback()
                    totals["errors"] += 1
                    say(f"ledger · ! laya links: {type(exc).__name__}: {exc}")
            if only is None:
                # Files no source holds any more: the reaper (or a rotation) took them. Rows stay.
                stamp = now()
                gone = [(stamp, p) for (p,) in conn.execute("SELECT path FROM files WHERE gone_at IS NULL") if p not in seen]
                conn.executemany("UPDATE files SET gone_at = ? WHERE path = ?", gone)
                totals["files_gone"] = len(gone)
            conn.execute(
                "UPDATE ingest_runs SET finished_at = ?, files_seen = ?, files_changed = ?, bytes_read = ?, "
                "bytes_archived = ?, errors = ? WHERE id = ?",
                (
                    now(),
                    totals["files_seen"],
                    totals["files_changed"],
                    totals["bytes_read"],
                    totals["bytes_archived"],
                    totals["errors"],
                    run_id,
                ),
            )
            conn.commit()
        finally:
            conn.close()
            try:
                (root_dir / PROGRESS_NAME).unlink()
            except OSError:
                pass
        totals["seconds"] = round(now() - started, 1)
        return totals


# ── status ─────────────────────────────────────────────────────────────────────


def _counts(conn: sqlite3.Connection, sql: str) -> dict[str, int]:
    return {str(k): int(v) for k, v in conn.execute(sql).fetchall()}


def ledger_status(
    root_dir: Path | None, *, roots: list[Root] | None = None, now: Callable[[], float] = time.time
) -> dict[str, Any]:
    """Counts only — never a message, a prompt or a path inside a conversation. What the bridge serves."""
    if root_dir is None:
        return {"enabled": False, "reason": "no ledger directory (TLDRACK_LEDGER_DIR or the data directory)"}
    db = root_dir / "ledger.sqlite"
    status: dict[str, Any] = {
        "enabled": True,
        "dir": str(root_dir).replace(str(Path.home()), "~", 1),
        "running": is_running(root_dir) if root_dir.is_dir() else False,
    }
    try:
        status["progress"] = json.loads((root_dir / PROGRESS_NAME).read_text())
    except (OSError, ValueError):
        status["progress"] = None
    if not db.exists():
        status.update(ingested=False)
        return status
    conn = connect(root_dir, readonly=True)
    try:
        status["ingested"] = True
        status["db_bytes"] = db.stat().st_size + sum(p.stat().st_size for p in (root_dir / "ledger.sqlite-wal",) if p.exists())
        status["sessions"] = _counts(conn, "SELECT source || ':' || kind, COUNT(*) FROM sessions GROUP BY 1")
        status["events"] = _counts(
            conn, "SELECT actor || ':' || kind || COALESCE(':' || decision, ''), COUNT(*) FROM events GROUP BY 1"
        )
        status["turns"] = conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0]
        status["messages"] = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        status["tool_calls"] = conn.execute("SELECT COUNT(*) FROM tool_calls").fetchone()[0]
        status["tool_decisions"] = _counts(conn, "SELECT COALESCE(decision_source, 'none'), COUNT(*) FROM tool_calls GROUP BY 1")
        status["bridge_rows"] = _counts(conn, "SELECT source, COUNT(*) FROM bridge_rows GROUP BY 1")
        files = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(size), 0), COALESCE(SUM(archive_size), 0), "
            "COALESCE(SUM(CASE WHEN gone_at IS NOT NULL THEN 1 ELSE 0 END), 0) "
            "FROM files WHERE role != 'side_ledger'"
        ).fetchone()
        status["files"] = {"count": files[0], "source_bytes": files[1], "archive_bytes": files[2], "outlived_source": files[3]}
        span = conn.execute("SELECT MIN(started_at), MAX(ended_at) FROM sessions").fetchone()
        status["span"] = {"first": span[0], "last": span[1]}
        last = conn.execute(
            "SELECT started_at, finished_at, files_changed, errors FROM ingest_runs "
            "WHERE finished_at IS NOT NULL ORDER BY id DESC LIMIT 1"
        ).fetchone()
        status["last_run"] = dict(last) if last else None
        status["at_risk"] = _at_risk(conn, roots, now())
    finally:
        conn.close()
    return status


def _at_risk(conn: sqlite3.Connection, roots: list[Root] | None, now: float) -> dict[str, Any]:
    """Claude transcripts within `AT_RISK_MARGIN_DAYS` of their account's reaper and not fully archived."""
    reapers: dict[str, int] = {}
    for root in roots or ():
        if root.source == "claude":
            reapers[root.profile] = reaper_days(root.base)
    count = 0
    oldest_age_days = None
    for profile, _size, _archived, mtime_ns in conn.execute(
        "SELECT profile, size, archived_bytes, mtime_ns FROM files "
        "WHERE source = 'claude' AND role = 'transcript' AND gone_at IS NULL AND archived_bytes < size"
    ):
        age = (now - mtime_ns / 1e9) / 86400
        limit = reapers.get(profile, DEFAULT_REAPER_DAYS)
        if age >= limit - AT_RISK_MARGIN_DAYS:
            count += 1
            oldest_age_days = age if oldest_age_days is None else max(oldest_age_days, age)
    return {
        "count": count,
        "oldest_age_days": round(oldest_age_days, 1) if oldest_age_days else None,
        "reaper_days": reapers or {"default": DEFAULT_REAPER_DAYS},
    }
