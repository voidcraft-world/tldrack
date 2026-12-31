"""Automatic cleanup: which finished worktrees go by themselves, and why every other one stays.

OFF until the operator switches it on (the bridge's `auto_cleanup` switch, Settings → FEATURES). On, a slow
background pass takes a worktree, its sessions and its branch, through `WorktreePlugin._clean_up`: the code a press
of CLEAN runs. This module never removes anything. It decides, and hands `_clean_up` the same decision to make again.

── What must hold ─────────────────────────────────────────────────────────────
All of it, read twice: once to choose, and once more from fresh reads inside `_clean_up`, after every question
that verb asks and before anything is touched. A question nobody could answer keeps the tree.

1. LANDED, by the ladder `landing.py` owns. "Absorbed" and "contained in" are evidence, not proof, and no rule here
   reads them. A tree whose branch has no commit of its own passes too, after `NO_WORK_WAIT_HOURS`: the base
   holds everything in it.
2. NOTHING WOULD BE LOST. `git status` is clean, untracked files included, and no file on the disk is one git was told
   not to look at (`hidden_edits`). `git worktree remove` deletes IGNORED files
   without a word, so they are listed, and each must be something the repository makes again (`is_rebuildable`).
3. NOBODY USES IT: no turn running, no terminal attached, no process standing inside, no lock and no half-done git
   operation, no unfinished LEAD run or task group that owns the branch, no open pull request.
4. IT IS OLD: the last commit, the last file change and the last agent activity are all older than the wait.

── Ignored files ──────────────────────────────────────────────────────────────
A closed list of names that a tool makes again (`REBUILDABLE_DIRS`), plus what the repository says of itself in
`.tldrack/worktree.json` (`rebuildable`). Anything else keeps the tree and is named: a `.env`, a log, a result. A
symlink is never at risk, wherever it points: removing the tree removes the link, and git does not follow it.

A repository can also name results it wants to keep but not in the tree (`preserve`). Those are COPIED to
`KEPT_DIR_NAME/<branch>-<tip>/` beside the plugin's other state, after the last question and before anything goes. A
copy that fails keeps the tree. More than `PRESERVE_MAX_BYTES` keeps it too: a disk is not freed by filling it.
Nothing here ever deletes a copy.

── A finished step of a LEAD run ──────────────────────────────────────────────
An open run holds its branches, and a long run held a hundred finished trees. The bridge says when a step closed with
its merge proven (`lead_closed_at`, `bridge/tldrack/tree_use.py`), and that step's tree goes `LEAD_STEP_WAIT_HOURS`
later, by every other rule here. The run's task group lets go of that lane too, once it reads the lane as delivered. Any
other task group still holds all its lanes until it is complete: nobody has said its parent is done with them.

── A pass ─────────────────────────────────────────────────────────────────────
One repository, at most `REMOVALS_MAX` trees, one at a time, at low priority (`create.low_priority`), oldest first.
The first surprise ends it: a tree that was free a moment ago and is refused now, or a git error, means this
machine is not in the state the pass believed. That tree then sits out for `SURPRISE_SECONDS`, so it cannot end every
later pass too. A tree kept for what is on its disk is not read again for `RECHECK_SECONDS`: the answer can only
be late, never wrong, and a repository with 200 trees must not be walked every quarter of an hour.

Only ended panes standing in the tree are closed with it (`ended_inside`), by the names the last question saw. A live
session is never closed: one inside keeps the tree, and one of the same name elsewhere is another repository's.

The tip is pinned under `refs/tldrack/archived/` before anything goes (`archive.py`), so `tldrack repo restore`
brings any of them back. Nothing is forced past a refusal.

── What it says ───────────────────────────────────────────────────────────────
One JSON line per removal in `worktree-auto-cleanup.jsonl`, beside the plugin's other state, and what the last
pass kept with a reason for each. A dry run judges EVERY tree by the same rules and changes nothing.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

from worktree import create as create_mod
from worktree import landing as landing_mod
from worktree.listing import main_worktree_path
from worktree.names import display_path, is_managed_path, session_name_for, slugify
from worktree.row_store import load_store_file, persist_atomically
from worktree.task_groups import delivered

#: The bridge's switch (`bridge/tldrack/features.py`). A plugin cannot import the host, so this is its copy.
AUTO_CLEANUP = "auto_cleanup"

WAIT_HOURS_DEFAULT = 24
WAIT_HOURS_MAX = 24 * 90
#: A branch with no commit of its own: a tree somebody made and has not started in yet looks exactly like it.
NO_WORK_WAIT_HOURS = 72
#: After a step of a LEAD run that is still open closed: the lead may read a neighbour's tree for a while.
LEAD_STEP_WAIT_HOURS = 48
REMOVALS_MAX = 5

#: Between two passes, and before the first one after a start or after the switch goes on: time to change one's mind.
PASS_SECONDS = 15 * 60.0
FIRST_PASS_SECONDS = 5 * 60.0
TICK_SECONDS = 30.0
RECHECK_SECONDS = 3 * 3600.0
SURPRISE_SECONDS = 24 * 3600.0
#: How long a pass waits for the landing proofs of rows nothing has measured yet.
SETTLE_SECONDS = 60.0
SETTLE_POLL_SECONDS = 2.0

STATUS_TIMEOUT_SECONDS = 60
HOUR = 3600.0

#: The most ignored results one tree may have copied out of it.
PRESERVE_MAX_BYTES = 200_000_000

KEPT_DIR_NAME = "worktree-kept-files"
LOG_FILE_NAME = "worktree-auto-cleanup.jsonl"
STATE_FILE_NAME = "worktree-auto-cleanup.json"
WAIT_FILE_NAME = "worktree-auto-cleanup-wait.json"
#: Removals held in memory for the view; the file keeps every line.
LOG_TAIL = 500
LOG_SHOWN = 20

#: Directories a tool makes again. Anything below one goes with it, tracked or not.
CACHE_DIRS = frozenset(
    {"node_modules", ".venv", "__pycache__", ".cache", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".vite", ".turbo"}
)
#: Safe only when the WHOLE directory is ignored: a repository that tracks its `dist/` can keep a secret beside it.
BUILD_DIRS = frozenset({"dist"})
REBUILDABLE_DIRS = CACHE_DIRS | BUILD_DIRS

#: Files in a worktree's private git directory that mean git, or a person using it, is part way through something.
GIT_LOCKS = ("index.lock", "HEAD.lock")
#: The time in a reflog entry: `<old> <new> <name> <email> <epoch> <zone>\t<what>`.
REFLOG_TIME = re.compile(rb"> (\d+) [+-]\d{4}(?:\t|\r?$)", re.MULTILINE)
REFLOG_TAIL_BYTES = 8192

#: Files a reason names before it counts the rest.
AT_RISK_SHOWN = 4
GIT_UNFINISHED = (
    "rebase-merge",
    "rebase-apply",
    "MERGE_HEAD",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "BISECT_LOG",
)


class Keep(NamedTuple):
    """Why a tree stays: a stable word for a caller, a sentence for the operator."""

    code: str
    reason: str


class GroupLane(NamedTuple):
    """A branch of an unfinished task group, and whether its own work already reached the base."""

    group: str
    delivered: bool


UNKNOWN = "unknown"


def age_text(seconds: float) -> str:
    hours = max(0, int(seconds // HOUR))
    if hours < 1:
        return "less than an hour"
    return f"{hours} h" if hours < 48 else f"{hours // 24} days"


def _young(code: str, what: str, at: float | None, now: float, wait: float) -> Keep | None:
    """A Keep while `at` is inside the wait. A stamp in the future is young; no stamp at all is unknown."""
    if at is None:
        return Keep(UNKNOWN, f"could not read when it had its {what}")
    return Keep(code, f"{what} {age_text(now - at)} ago") if now - at < wait else None


# ── rule 1, and what git's listing alone can say ────────────────────────────────


def listing_keep(
    record: dict,
    row: dict | None,
    *,
    base: str,
    managed: bool,
    creating: bool,
    publishing: bool,
    lane: GroupLane | None,
) -> Keep | None:
    """What the listing, the ladder and this plugin's own jobs say. Pure."""
    if not managed:
        return Keep("outside", "outside the rack's worktree folder")
    if record.get("locked"):
        return Keep("locked", "locked in git")
    if record.get("prunable"):
        return Keep("missing", "its folder is missing: PRUNE drops the record")
    if not record.get("branch"):
        return Keep("detached", "no branch is checked out")
    if creating:
        return Keep("creating", "still being created")
    if row is None:
        return Keep(UNKNOWN, "could not read its branch")
    if row.get("is_base"):
        return Keep("base", f"holds {base}")
    if publishing:
        return Keep("pr", "a pull request is being opened")
    pr = row.get("pr") or {}
    if pr.get("state") == "open":
        return Keep("pr", f"PR #{pr.get('number')} is open")
    if lane is not None and not lane.delivered:
        return _group_keep(lane)
    if row.get("landed") is not True:
        if row.get("content") == "pending":
            return Keep("checking", "still being checked")
        return Keep("unproven", f"not proven landed in {base}")
    return None


def _group_keep(lane: GroupLane) -> Keep:
    return Keep("task_group", f"part of the unfinished task group '{lane.group}'")


def has_own_work(row: dict) -> bool:
    """`landing.work_landed`: a landed branch that carried commits of its own."""
    return landing_mod.work_landed(row.get("landing"))


def wait_seconds(row: dict, wait_hours: float) -> float:
    return HOUR * (wait_hours if has_own_work(row) else max(wait_hours, NO_WORK_WAIT_HOURS))


# ── rule 3 ─────────────────────────────────────────────────────────────────


def use_keep(
    use: dict | None, occupants: list[str] | None, *, now: float, wait: float, lane: GroupLane | None = None
) -> Keep | None:
    """Who uses it: the bridge's word (`tree_use` in the context) and `lsof`'s. Pure."""
    if use is None:
        return Keep(UNKNOWN, "this bridge cannot say who uses it")
    # Absent on a bridge from before it: then every lane of an open run stays, as it did.
    closed_at = use.get("lead_closed_at") if use.get("lead") else None
    if use.get("lead") and closed_at is None:
        return Keep("lead", f"a lane of the unfinished LEAD run {use['lead']}")
    if lane is not None and closed_at is None:
        return _group_keep(lane)
    if closed_at is not None:
        young = _young(
            "step_age", f"its step of LEAD run {use['lead']} closed", closed_at, now, max(wait, LEAD_STEP_WAIT_HOURS * HOUR)
        )
        if young is not None:
            return young
    for session in use.get("sessions") or []:
        name = session.get("session")
        if session.get("attached"):
            return Keep("attached", f"a terminal is attached to {name}")
        # An ended pane has no agent. Any other state than idle is a turn, or a state nobody could name.
        if not session.get("exited") and session.get("state") != "free":
            busy = session.get("state") in ("busy", "background", "attention")
            return Keep("turn", f"{name} is working" if busy else f"cannot tell whether {name} is working")
    if occupants is None:
        return Keep(UNKNOWN, "could not tell whether anything runs inside")
    if occupants:
        return Keep("occupied", f"{', '.join(occupants)} running inside")
    last = use.get("last_active_at")
    return _young("session_age", "last agent activity", last, now, wait) if last is not None else None


# ── rules 2 and 4: what is on the disk ─────────────────────────────────────────


def is_rebuildable(entry: str, own: Iterable[str] = ()) -> bool:
    """May the ignored `entry` go? `entry` is git's own spelling: relative, a directory ends in `/`. Pure.

    `own` is the repository's list (`is_named`)."""
    parts = [part for part in entry.split("/") if part]
    if not parts:
        return False
    if CACHE_DIRS & set(parts[:-1]) or (entry.endswith("/") and parts[-1] in REBUILDABLE_DIRS):
        return True
    return is_named(entry, own)


def is_named(entry: str, own: Iterable[str]) -> bool:
    """Is `entry` on a repository's own list: a bare name matches at any depth, a path matches itself and what is below
    it. Pure."""
    parts = [part for part in entry.split("/") if part]
    plain = "/".join(parts)
    return any(name in parts if "/" not in name else plain == name or plain.startswith(name + "/") for name in own)


def build_status_command(path: str) -> list[str]:
    """Every flag is said, so no setting of the operator's can hide an untracked file from this one reader."""
    return [
        "git",
        "--no-optional-locks",
        "-c",
        "core.fsmonitor=false",
        "-C",
        path,
        "status",
        "--porcelain=v1",
        "-z",
        "--untracked-files=normal",
        "--ignored=matching",
        "--ignore-submodules=none",
    ]


def parse_status(text: str) -> tuple[bool, list[str]]:
    """`(is anything uncommitted, the ignored entries)`. Pure."""
    entries = [entry for entry in text.split("\0") if entry]
    ignored = [entry[3:] for entry in entries if entry.startswith("!! ")]
    return len(ignored) != len(entries), ignored


def hidden_edits(path: str) -> list[str] | None:
    """The tracked files on the disk that git was told not to look at (`assume-unchanged`, `skip-worktree`), None when
    git could not say. An edit in one shows in no `git status`, so `git worktree remove` would take it without a
    word. A path a sparse checkout left out carries the same mark and is not on the disk."""
    code, out, _err = create_mod.run_bounded(["git", "-C", path, "ls-files", "-v", "-z"], STATUS_TIMEOUT_SECONDS)
    if code != 0:
        return None
    marked = (entry[2:] for entry in out.split("\0") if entry and (entry[0] == "S" or entry[0].islower()))
    return [name for name in marked if os.path.lexists(os.path.join(path, name))]


def ended_inside(use: dict) -> list[str]:
    """The sessions that go with the tree: ended panes standing in it. A name is no proof, because two repositories
    can have a branch, and so a session, of one name."""
    return [s["session"] for s in use.get("sessions") or [] if s.get("exited") and s.get("inside")]


def git_dir_of(path: str) -> str | None:
    """The private git directory a worktree's `.git` file names."""
    try:
        text = Path(path, ".git").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    if not text.startswith("gitdir: "):
        return None
    named = os.path.normpath(os.path.join(path, text[len("gitdir: ") :]))
    return named if os.path.isdir(named) else None


def newest_change(path: str, own: Iterable[str], *, since: float) -> tuple[float, str] | None:
    """`(when, relative path)` of the newest file or directory change in the tree, None when it could not be
    read. Stops at the first one newer than `since`: that one already keeps the tree.

    Rebuildable directories are skipped, links are not followed. The INDEX is no witness: `git status`
    rewrites it, and the harbor runs that every few seconds."""
    newest: tuple[float, str] | None = None
    own = tuple(own)
    stack = [""]
    try:
        while stack:
            folder = stack.pop()
            here = os.path.join(path, folder) if folder else path
            seen = [(os.lstat(here).st_mtime, folder or ".")]
            with os.scandir(here) as entries:
                for entry in entries:
                    name = f"{folder}/{entry.name}" if folder else entry.name
                    if name == ".git" or entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if not is_rebuildable(f"{name}/", own):
                            stack.append(name)
                    elif not is_rebuildable(name, own):
                        seen.append((entry.stat(follow_symlinks=False).st_mtime, name))
            newest = max([*seen, *([newest] if newest else [])])
            if newest[0] > since:
                return newest
    except OSError:
        return None
    return newest


def last_moved(git_dir: str) -> float | None:
    """When HEAD last moved (a commit, a checkout, a reset), by the reflog's own last entry. Never the file's date:
    `git gc` rewrites every worktree's reflog at once. None with no reflog, which a repository can turn off: the
    commit and the files still speak."""
    try:
        with open(os.path.join(git_dir, "logs", "HEAD"), "rb") as handle:
            handle.seek(max(0, os.fstat(handle.fileno()).st_size - REFLOG_TAIL_BYTES))
            entries = REFLOG_TIME.findall(handle.read())
    except OSError:
        return None
    return float(entries[-1]) if entries else None


def bytes_in(path: str) -> int:
    """The size of a file, or of every file below a directory. Links are not followed. An unreadable entry raises."""
    if os.path.islink(path) or not os.path.isdir(path):
        return os.lstat(path).st_size

    def stop(error: OSError) -> None:
        raise error

    return sum(os.lstat(os.path.join(at, name)).st_size for at, _dirs, files in os.walk(path, onerror=stop) for name in files)


def copy_out(path: str, entries: Iterable[str], to: Path) -> str | None:
    """Copy each ignored entry of the tree at `path` below `to`, under the same relative path. Why not, when it failed."""
    try:
        for entry in entries:
            source, target = os.path.join(path, entry.rstrip("/")), to / entry.rstrip("/")
            target.parent.mkdir(parents=True, exist_ok=True)
            if os.path.isdir(source):
                shutil.copytree(source, target, symlinks=True, dirs_exist_ok=True)
            else:
                shutil.copy2(source, target)
    except (OSError, shutil.Error) as exc:
        return f"could not copy its results out ({type(exc).__name__})"
    return None


def disk_keep(
    path: str,
    own: Iterable[str],
    *,
    now: float,
    wait: float,
    preserve: Iterable[str] = (),
    results: list[str] | None = None,
) -> Keep | None:
    """Read the tree itself, cheapest question first. `results` receives the ignored entries on the repository's
    `preserve` list, which the caller copies out before the tree goes."""
    git_dir = git_dir_of(path)
    if git_dir is None:
        return Keep(UNKNOWN, "could not read its git directory")
    for name in (*GIT_LOCKS, *GIT_UNFINISHED):
        try:
            since = os.lstat(os.path.join(git_dir, name)).st_mtime
        except FileNotFoundError:
            continue
        except OSError:
            return Keep(UNKNOWN, f"could not read {name} in its git directory")
        if name in GIT_UNFINISHED:
            return Keep("git_busy", f"a git operation is unfinished ({name})")
        # A command that was killed leaves its lock for ever. Only the operator can say it is dead, so say how old it is.
        return Keep(
            "git_busy",
            f"git left {name} in it {age_text(now - since)} ago" if now - since >= HOUR else f"git is working in it ({name})",
        )
    moved = last_moved(git_dir)
    if moved is not None and (young := _young("head_age", "last commit or checkout", moved, now, wait)):
        return young
    code, out, _err = create_mod.run_bounded(build_status_command(path), STATUS_TIMEOUT_SECONDS)
    if code != 0:
        return Keep(UNKNOWN, "could not read its git status")
    dirty, ignored = parse_status(out)
    if dirty:
        return Keep("dirty", "uncommitted or untracked files")
    hidden = hidden_edits(path)
    if hidden is None:
        return Keep(UNKNOWN, "could not read which files git was told to pass over")
    if hidden:
        return Keep("hidden", f"git was told to ignore edits to {hidden[0]}")
    own = tuple(own)
    at_risk = [e for e in ignored if not is_rebuildable(e, own) and not os.path.islink(os.path.join(path, e.rstrip("/")))]
    preserve = tuple(preserve)
    saved = [entry for entry in at_risk if is_named(entry, preserve)]
    at_risk = [entry for entry in at_risk if entry not in saved]
    if at_risk:
        more = f" and {len(at_risk) - AT_RISK_SHOWN} more" if len(at_risk) > AT_RISK_SHOWN else ""
        return Keep("ignored", f"would lose {', '.join(at_risk[:AT_RISK_SHOWN])}{more}")
    try:
        size = sum(bytes_in(os.path.join(path, entry.rstrip("/"))) for entry in saved)
    except OSError:
        return Keep(UNKNOWN, f"could not read {saved[0]}")
    if size > PRESERVE_MAX_BYTES:
        return Keep(
            "too_big", f"{', '.join(saved)}: {size // 10**6} MB to copy out, over the {PRESERVE_MAX_BYTES // 10**6} MB limit"
        )
    if results is not None:
        results[:] = saved
    changed = newest_change(path, own, since=now - wait)
    if changed is None:
        return Keep(UNKNOWN, "could not read its files")
    if now - changed[0] < wait:
        return Keep("file_age", f"{changed[1]} changed {age_text(now - changed[0])} ago")
    return None


# ── the runner ────────────────────────────────────────────────────────────────


@dataclass
class Removal:
    """What `_clean_up` is handed for an automatic run, and what it hands back."""

    #: The whole decision again, on `(row, record)` read by `_clean_up` itself: a reason, or None to go on.
    judge: Callable[[dict, dict], str | None]
    #: The ended panes `judge` saw in the tree, and the only sessions an automatic run closes.
    sessions: list[str] = field(default_factory=list)
    #: The ignored results `judge` found, and where `save` copies them: called once every question is answered.
    results: list[str] = field(default_factory=list)
    kept_at: Path | None = None
    archived: str | None = None
    removed: bool = False
    #: Why the branch outlived its tree, when it did.
    branch_kept: str | None = None

    def save(self, path: str) -> str | None:
        """Copy the results out of the tree at `path`. None when they are safe, or when there are none."""
        return copy_out(path, self.results, self.kept_at) if self.results and self.kept_at is not None else None


@dataclass(frozen=True)
class Repository:
    """What this module asks of the plugin that serves one repository."""

    key: str
    label: str
    base: str
    root: Path
    #: The repository's own list, read when asked: an entry the operator takes off protects its files at once.
    rebuildable: Callable[[], tuple[str, ...]]
    preserve: Callable[[], tuple[str, ...]]
    #: Every local branch, swept and judged now, or why not.
    rows: Callable[[], tuple[list[dict], str | None]]
    records: Callable[[], list[dict]]
    creating: Callable[[], set[str]]
    publishing: Callable[[], set[str]]
    #: Every branch in an unfinished task group.
    groups: Callable[[], dict[str, GroupLane]]
    uses: Callable[[list[dict]], dict[str, dict] | None]
    remove: Callable[[str, Removal], str | None]
    #: Ask for a fresh list of pull requests, when the one held is old.
    refresh: Callable[[], None]
    log: Callable[[str], None]


@dataclass
class Survey:
    take: list[dict] = field(default_factory=list)
    keep: list[dict] = field(default_factory=list)
    #: Trees a pass did not read, because it had enough.
    waiting: int = 0


class Refused(Exception):
    """The repository could not be read: nothing was decided."""


def _keep_row(record: dict, keep: Keep) -> dict:
    path = display_path(record.get("path") or "")
    return {"branch": record.get("branch"), "path": path, "code": keep.code, "reason": keep.reason}


def _read_log(text: str) -> list[dict]:
    rows = []
    for line in text.splitlines()[-LOG_TAIL:]:
        try:
            row = json.loads(line)
        except ValueError:
            continue  # a line cut short by a full disk
        if isinstance(row, dict) and isinstance(row.get("at"), (int, float)) and isinstance(row.get("branch"), str):
            rows.append(row)
    return rows


def _read_object(text: str) -> dict | None:
    data = json.loads(text)
    return data if isinstance(data, dict) else None


def valid_wait(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= WAIT_HOURS_MAX


def wait_setting(wait: WaitHours, save: Callable[[object, object], None]) -> dict:
    """The wait as an entry of the bridge's list of settings (`bridge/tldrack/settings_catalogue.py`)."""
    return {
        "key": "auto_cleanup_wait_hours",
        "title": "Automatic cleanup: hours a finished worktree waits",
        "tab": "features",
        "kind": "number",
        "min": 1,
        "max": WAIT_HOURS_MAX,
        "value": wait.get(),
        "default": WAIT_HOURS_DEFAULT,
        "does": "How long a finished worktree stays idle before the automatic cleanup may take it, in every repository. It "
        "counts only while Automatic cleanup is on.",
        "cost": "A shorter wait removes finished worktrees sooner. The branch tip is kept, and `tldrack repo restore` brings "
        "it back.",
        "marks": ["acts"],
        "apply": save,
        "ordinary": lambda now, asked: asked >= now,
    }


class WaitHours:
    """The operator's wait, one for every repository. Written by a page, so it is a number in a range and nothing else."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()

    def get(self) -> int:
        with self._lock:
            stored = (load_store_file(self._path, _read_object, None) or {}).get("wait_hours")
        return stored if isinstance(stored, int) and valid_wait(stored) else WAIT_HOURS_DEFAULT

    def set(self, hours: int) -> None:
        with self._lock:
            persist_atomically(self._path, json.dumps({"version": 1, "wait_hours": hours}), kept="the wait")


class AutoCleanup:
    """One repository's automatic cleanup. `AutoCleanupLoop` decides when a pass runs."""

    def __init__(
        self,
        repo: Repository,
        *,
        state_dir: Path,
        wait: WaitHours,
        start_thread: Callable[[Callable[[], None], str], None],
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._repo = repo
        self.wait = wait
        self._start_thread = start_thread
        self._clock = clock
        self._sleep = sleep
        self._log_path = state_dir / LOG_FILE_NAME
        self._state_path = state_dir / STATE_FILE_NAME
        self._kept_root = state_dir / KEPT_DIR_NAME
        self._lock = threading.Lock()
        self._removed: list[dict] = load_store_file(self._log_path, _read_log, [])
        self._last_pass: dict | None = load_store_file(self._state_path, _read_object, None)
        self._preview: dict | None = None
        #: `{path: (tip, until, why)}`: the trees not worth reading again yet (the module's note, § A pass).
        self._resting: dict[str, tuple[object, float, Keep]] = {}

    # -- judging --------------------------------------------------------------
    def _settled_rows(self, branches: set[str]) -> list[dict]:
        """The rows, once the background proofs have reached every one of `branches`, or `SETTLE_SECONDS` have gone by."""
        deadline = self._clock() + SETTLE_SECONDS
        while True:
            rows, error = self._repo.rows()
            if error is not None:
                raise Refused(error)
            if (
                not any(row.get("content") == "pending" and row["branch"] in branches for row in rows)
                or self._clock() >= deadline
            ):
                return rows
            self._sleep(SETTLE_POLL_SECONDS)

    def _listing(self, record: dict, row: dict | None, jobs: tuple[set[str], set[str], dict[str, GroupLane]]) -> Keep | None:
        creating, publishing, groups = jobs
        branch = record.get("branch")
        keep = listing_keep(
            record,
            row,
            base=self._repo.base,
            managed=is_managed_path(record.get("path"), self._repo.root),
            creating=branch in creating,
            publishing=branch in publishing,
            lane=groups.get(branch or ""),
        )
        if keep is not None or row is None:
            return keep
        return self._idle(row, _young("commit_age", "last commit", row.get("committed_at"), self._clock(), self._wait_for(row)))

    def _jobs(self) -> tuple[set[str], set[str], dict[str, GroupLane]]:
        return self._repo.creating(), self._repo.publishing(), self._repo.groups()

    def _wait_for(self, row: dict) -> float:
        return wait_seconds(row, self.wait.get())

    def _idle(self, row: dict, keep: Keep | None) -> Keep | None:
        """An age reason on a branch with no commit of its own says which wait it is held to."""
        if keep is None or has_own_work(row) or not keep.code.endswith("_age"):
            return keep
        return Keep(keep.code, f"{keep.reason}, and no commit of its own ({age_text(self._wait_for(row))} wait)")

    def _use(self, records: list[dict]) -> tuple[dict[str, dict], dict[str, list[str] | None]]:
        paths = [record["path"] for record in records]
        asked = [{"path": r["path"], "branch": r["branch"], "session": session_name_for(r["branch"])} for r in records]
        try:
            uses = self._repo.uses(asked) or {}
        except Exception as exc:  # noqa: BLE001 — a host that cannot answer keeps every tree
            self._repo.log(f"  worktree: automatic cleanup could not ask who uses the worktrees — {type(exc).__name__}: {exc}")
            uses = {}
        return uses, landing_mod.sweep_occupants(paths) if paths else {}

    def judge(self, row: dict, record: dict, ended: list[str] | None = None, results: list[str] | None = None) -> Keep | None:
        """Every rule on one tree, every answer read now. `ended` receives the sessions that go with it, `results` the
        ignored files to copy out of it first."""
        jobs = self._jobs()
        keep = self._listing(record, row, jobs)
        if keep is not None:
            return keep
        path, now, wait = record["path"], self._clock(), self._wait_for(row)
        uses, occupants = self._use([record])
        if ended is not None:
            ended[:] = ended_inside(uses.get(path) or {})
        keep = use_keep(uses.get(path), occupants.get(path), now=now, wait=wait, lane=jobs[2].get(record["branch"]))
        return self._idle(row, keep or self._disk(path, now=now, wait=wait, results=results))

    def _disk(self, path: str, *, now: float, wait: float, results: list[str] | None = None) -> Keep | None:
        own, preserve = self._repo.rebuildable(), self._repo.preserve()
        return disk_keep(path, own, now=now, wait=wait, preserve=preserve, results=results)

    def survey(self, *, limit: int | None, step: Callable[[int, int], None] | None = None) -> Survey:
        """Judge the repository's trees, oldest commit first. `limit` is a pass's: it stops at that many to take,
        and passes over what rests. None reads every tree, resting or not."""
        records = self._repo.records()
        if not records:
            raise Refused("git listed no worktrees")
        rows = {row["branch"]: row for row in self._settled_rows({record.get("branch") or "" for record in records})}
        main, jobs, found = main_worktree_path(records), self._jobs(), Survey()
        open_records = []
        for record in records:
            if record.get("path") == main:
                continue
            keep = self._listing(record, rows.get(record.get("branch") or ""), jobs)
            if keep is None:
                open_records.append(record)
            else:
                found.keep.append(_keep_row(record, keep))
        open_records.sort(key=lambda record: rows[record["branch"]].get("committed_at") or 0)
        uses, occupants = self._use(open_records)
        for index, record in enumerate(open_records):
            path, row, now = record["path"], rows[record["branch"]], self._clock()
            if limit is not None and len(found.take) >= limit:
                found.waiting = len(open_records) - index
                break
            wait = self._wait_for(row)
            lane = jobs[2].get(record["branch"])
            keep = self._idle(row, use_keep(uses.get(path), occupants.get(path), now=now, wait=wait, lane=lane))
            if keep is None and limit is not None:
                keep = self._rested(path, row, now)
            if keep is None:
                keep = self._idle(row, self._disk(path, now=now, wait=wait))
                if keep is not None and limit is not None:
                    self._resting[path] = (row.get("oid"), now + RECHECK_SECONDS, keep)
            if keep is None:
                found.take.append(self._take_row(record, row, uses.get(path) or {}))
            else:
                found.keep.append(_keep_row(record, keep))
            if step is not None:
                step(index + 1, len(open_records))
        return found

    def _rested(self, path: str, row: dict, now: float) -> Keep | None:
        held = self._resting.get(path)
        if held is None:
            return None
        tip, until, keep = held
        if tip == row.get("oid") and now < until:
            return keep
        del self._resting[path]
        return None

    @staticmethod
    def _take_row(record: dict, row: dict, use: dict) -> dict:
        landing = row.get("landing") or {}
        return {
            "branch": record["branch"],
            "path": display_path(record["path"]),
            "tip": row.get("oid"),
            "how": landing.get("how") if has_own_work(row) else "no commit of its own",
            "pr": landing.get("pr"),
            "committed_at": row.get("committed_at"),
            "sessions": ended_inside(use),
        }

    # -- a pass ---------------------------------------------------------------
    def run_pass(self, still_on: Callable[[], bool]) -> dict:
        """One pass. Its account is kept and returned; it never raises."""
        account: dict = {"at": self._clock(), "removed": 0, "kept": [], "waiting": 0, "stopped": None}
        try:
            with create_mod.low_priority():
                self._repo.refresh()
                found = self.survey(limit=REMOVALS_MAX)
                account["kept"], account["waiting"] = found.keep, found.waiting
                for tree in found.take:
                    if not still_on():
                        account["stopped"] = "switched off during the pass"
                        break
                    surprise = self._take(tree)
                    if surprise is not None:
                        account["stopped"] = f"{tree['branch']}: {surprise}"
                        break
                    account["removed"] += 1
        except Refused as exc:
            account["stopped"] = str(exc)
        except Exception as exc:  # noqa: BLE001 — the loop must live, and the operator must see it
            account["stopped"] = f"{type(exc).__name__}: {exc}"
        if account["stopped"]:
            self._repo.log(f"  worktree: automatic cleanup of {self._repo.label} stopped — {account['stopped']}")
        with self._lock:
            self._last_pass = account
        persist_atomically(self._state_path, json.dumps(account), kept="the last pass")
        return account

    def _take(self, tree: dict) -> str | None:
        """Remove one tree through the plugin. None when it is gone and its branch with it."""
        branch = tree["branch"]
        try:
            # Before anything goes: a removal that could not be written down must not happen.
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            handle = self._log_path.open("a", encoding="utf-8")
        except OSError as exc:
            return f"could not open the log ({type(exc).__name__})"

        def judge(row: dict, record: dict) -> str | None:
            keep = self.judge(row, record, removal.sessions, removal.results)
            return keep.reason if keep is not None else None

        removal = Removal(judge=judge, kept_at=self._kept_root / f"{slugify(branch)}-{tree['tip'][:8]}")
        with handle:
            refusal = self._repo.remove(branch, removal)
            if removal.removed:
                line = {
                    "at": self._clock(),
                    "branch": branch,
                    "tip": tree["tip"],
                    "path": tree["path"],
                    "how": tree["how"],
                    "pr": tree["pr"],
                    "archived": removal.archived,
                    "branch_kept": removal.branch_kept,
                    "results": display_path(str(removal.kept_at)) if removal.results else None,
                }
                handle.write(json.dumps(line) + "\n")
                with self._lock:
                    self._removed = [*self._removed, line][-LOG_TAIL:]
        surprise = refusal or (f"the worktree went, its branch stayed: {removal.branch_kept}" if removal.branch_kept else None)
        if surprise is not None:
            path = os.path.expanduser(tree["path"])
            self._resting[path] = (tree["tip"], self._clock() + SURPRISE_SECONDS, Keep("surprise", f"stopped a pass: {surprise}"))
        return surprise

    # -- the dry run -------------------------------------------------------------
    def start_preview(self) -> bool:
        """Judge every tree in the background and keep the answer. False when one is already running."""
        with self._lock:
            if self._preview is not None and self._preview["status"] == "running":
                return False
            self._preview = {"status": "running", "done": 0, "total": 0}
        try:
            self._start_thread(self._run_preview, "worktree-auto-preview")
        except Exception as exc:  # noqa: BLE001 — thread exhaustion
            self._set_preview({"status": "error", "error": f"could not start: {type(exc).__name__}"})
        return True

    def _run_preview(self) -> None:
        def step(done: int, total: int) -> None:
            self._set_preview({"status": "running", "done": done, "total": total})

        try:
            with create_mod.low_priority():
                found = self.survey(limit=None, step=step)
        except Refused as exc:
            self._set_preview({"status": "error", "error": str(exc)})
        except Exception as exc:  # noqa: BLE001 — a crash must not read as "running" for ever
            self._set_preview({"status": "error", "error": f"{type(exc).__name__}: {exc}"})
        else:
            self._set_preview({"status": "ready", "at": self._clock(), "take": found.take, "keep": found.keep})

    def _set_preview(self, preview: dict) -> None:
        with self._lock:
            self._preview = preview

    # -- the views ------------------------------------------------------------
    def view(self) -> dict:
        """What the REPO view draws: the last pass, today's count, the newest removals."""
        with self._lock:
            removed, last = self._removed, self._last_pass
        now = self._clock()
        day = time.localtime(now)[:3]
        return {
            "wait_hours": self.wait.get(),
            "no_work_wait_hours": NO_WORK_WAIT_HOURS,
            "per_pass": REMOVALS_MAX,
            "today": sum(time.localtime(row["at"])[:3] == day for row in removed),
            "removed": [{key: row.get(key) for key in ("at", "branch", "how", "pr")} for row in reversed(removed[-LOG_SHOWN:])],
            "last_pass": last,
        }

    def preview(self) -> dict | None:
        with self._lock:
            return dict(self._preview) if self._preview is not None else None

    def pinned(self) -> set[str]:
        """The tips this module archived, so the ARCHIVED list can tell them from the operator's own forced deletes."""
        with self._lock:
            return {row["tip"] for row in self._removed if row.get("archived") and isinstance(row.get("tip"), str)}


class AutoCleanupLoop:
    """The one timer: every `PASS_SECONDS`, one repository, in turn."""

    def __init__(
        self,
        units: list[AutoCleanup],
        *,
        switched_on: Callable[[], bool],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._units = units
        self._switched_on = switched_on
        self._clock = clock
        self._stop = threading.Event()
        self._turn = 0
        #: None while the switch is off: going on starts the first wait again.
        self.next_pass_at: float | None = None

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name="worktree-auto-cleanup").start()

    def stop(self) -> None:
        self._stop.set()

    def on(self) -> bool:
        return not self._stop.is_set() and self._switched_on()

    def _run(self) -> None:
        while not self._stop.wait(TICK_SECONDS):
            self.tick()

    def tick(self) -> None:
        if not self.on():
            self.next_pass_at = None
            return
        now = self._clock()
        if self.next_pass_at is None:
            self.next_pass_at = now + FIRST_PASS_SECONDS
        if now < self.next_pass_at:
            return
        unit = self._units[self._turn % len(self._units)]
        self._turn += 1
        unit.run_pass(self.on)
        self.next_pass_at = self._clock() + PASS_SECONDS


def unfinished(groups: Iterable[dict]) -> dict[str, GroupLane]:
    """Every lane of a task group that is not complete, under each name the lane goes by. A branch in two groups is
    delivered only when both say so."""
    found: dict[str, GroupLane] = {}
    for group in groups:
        if group.get("phase") == "complete":
            continue
        for worker in group.get("workers") or []:
            for key in ("branch", "publication_branch", "approved_publication_branch"):
                held = found.get(worker.get(key) or "")
                if worker.get(key) and (held is None or held.delivered):
                    found[worker[key]] = GroupLane(str(group.get("label") or group.get("id")), delivered(worker))
    return found
