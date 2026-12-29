"""Who is using a worktree, as this bridge knows it: the sessions in it, when an agent last worked there, and
whether an unfinished LEAD run owns its branch.

The worktree plugin asks before its automatic cleanup removes a tree (`plugins/worktree/worktree/auto_cleanup.py`
owns the rules; this module only answers). Git and `lsof` tell the plugin what is on the disk and who stands in it.
Neither can tell it that a turn is running in a session whose working directory is somewhere else, that the last agent left
an hour ago, or that a run still needs the branch. The bridge can.

WHAT PUTS A SESSION IN A TREE. Any one of: its working directory is inside; its tools act there (`work_trees.py`
§ WHAT WINS ON THE ROW, the row's `work_tree`); or it carries the name the plugin gives that branch's session,
because that session is the one a cleanup ends.

WHEN AN AGENT LAST WORKED THERE (`last_active_at`, epoch seconds, None when nothing here remembers one). The newest of:
a live session's last report (or its start, for one that has reported nothing since this bridge came up); when a
session that is gone was last seen, or closed; and the newest Claude transcript written from that directory. The
transcripts reach back past the session records' seven days. Claude files them under a folder named after the directory, every
character that is not a letter or a digit turned into `-`, so two directories can share a name: a folder counts for
the listed tree with the LONGEST name it could belong to, and a wrong guess only keeps a tree longer.
A repository may LINK its worktrees' folders to one shared folder, so a conversation can be resumed from any of them.
Then the name says nothing: one agent anywhere would date every tree. For a shared folder each transcript is read
instead, for the directories it names itself.

NOT KNOWN IS NOT NO. `TreeUse` answers None until the handler has bound it, and an error passes through: the caller keeps
every tree it could not ask about.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache

from tldrack.lead.runs import branch_for

#: One tree the plugin asks about: `{path, branch, session}`.
Tree = Mapping[str, str | None]

#: How much of a transcript's start, and of its end, is read for the directories it names.
TRANSCRIPT_END_BYTES = 65_536
TRANSCRIPT_CWD = re.compile(rb'"cwd":\s*("(?:[^"\\]|\\.)*")')


@dataclass(frozen=True)
class Lane:
    """A branch an open LEAD run still needs. `repo` None is the plugin's default repository, so it matches any."""

    repo: str | None
    #: The exact branch, or, with `below`, every branch whose name starts with it.
    branch: str
    run: str
    below: bool = False

    def holds(self, repo: str, branch: str | None) -> bool:
        if branch is None or self.repo not in (None, repo):
            return False
        return branch.startswith(self.branch) if self.below else branch == self.branch


@dataclass(frozen=True)
class Known:
    """What the bridge knows at one moment, already read: `uses` joins it to the trees."""

    rows: list[dict]
    #: Sessions that are gone: `(name, where it worked, when it was last seen)`.
    left: list[tuple[str, str | None, float]] = field(default_factory=list)
    lanes: list[Lane] = field(default_factory=list)
    #: `(transcript folder name, its newest write)`.
    transcripts: list[tuple[str, float]] = field(default_factory=list)
    #: `(a directory a transcript in a shared folder worked in, that transcript's write)`.
    worked: list[tuple[str, float]] = field(default_factory=list)


def transcript_folder(path: str) -> str:
    """The folder name Claude Code files a directory's transcripts under."""
    return re.sub(r"[^A-Za-z0-9]", "-", path)


@lru_cache(maxsize=8192)
def _worked_in(path: str, size: int, _written: int) -> tuple[str, ...]:
    """The working directories a transcript names near its start and its end. Kept until the file is written again."""
    with open(path, "rb") as handle:
        text = handle.read(TRANSCRIPT_END_BYTES)
        if size > len(text):
            handle.seek(max(len(text), size - TRANSCRIPT_END_BYTES))
            text += b"\n" + handle.read(TRANSCRIPT_END_BYTES)
    return tuple({json.loads(found) for found in TRANSCRIPT_CWD.findall(text)})


def newest_transcripts(roots: Iterable[str]) -> tuple[list[tuple[str, float]], list[tuple[str, float]]]:
    """`(folders, places)`: each transcript folder of each Claude account with its newest `.jsonl` write, and, for a
    folder that others are linked to, each directory its transcripts worked in with that transcript's write. What
    cannot be read is skipped: it is one more witness of activity, never the only one."""
    folders: list[tuple[str, float]] = []
    places: list[tuple[str, float]] = []
    for root in roots:
        base = os.path.join(root, "projects")
        try:
            entries = [entry for entry in os.scandir(base) if entry.is_dir()]
        except OSError:
            continue
        shared = {os.path.realpath(entry.path) for entry in entries if entry.is_symlink()}
        own = {os.path.realpath(entry.path): entry.name for entry in entries if not entry.is_symlink()}
        for path in {*own, *shared}:
            try:
                written = [(entry.path, entry.stat()) for entry in os.scandir(path) if entry.name.endswith(".jsonl")]
            except OSError:
                continue
            if path not in shared:
                folders += [(own[path], max(stat.st_mtime for _file, stat in written))] if written else []
                continue
            for file, stat in written:
                try:
                    places += [(where, stat.st_mtime) for where in _worked_in(file, stat.st_size, stat.st_mtime_ns)]
                except (OSError, ValueError):
                    continue
    return folders, places


def _holder(place: str, keys: list[str], separator: str) -> str | None:
    """The longest of `keys` that is `place` or holds it. `keys` come longest first."""
    return next((key for key in keys if place == key or place.startswith(key + separator)), None)


def uses(repo: str, trees: list[Tree], known: Known, now: float) -> dict[str, dict]:
    """`{path: {sessions: [{session, state, attached, exited, inside}], last_active_at, lead}}` for every tree.
    `inside` is the working directory's word alone: a session that only acts in the tree from elsewhere is not in it.
    Pure but for `realpath`: `/tmp` is `/private/tmp` on macOS, and either side may be spelled the other way."""
    found: dict[str, dict] = {str(t["path"]): {"sessions": [], "last_active_at": None, "lead": None} for t in trees}
    real = {os.path.realpath(path): path for path in found}
    by_length = sorted(real, key=len, reverse=True)
    folders = {transcript_folder(path): given for path, given in real.items()}
    by_folder = sorted(folders, key=len, reverse=True)
    named = {str(t["session"]): str(t["path"]) for t in trees if t.get("session")}

    def places(name: object, *paths: object) -> set[str]:
        inside = {_holder(os.path.realpath(p), by_length, "/") for p in paths if isinstance(p, str) and os.path.isabs(p)}
        return {real[path] for path in inside if path is not None} | ({named[name]} if name in named else set())

    def active(path: str, at: float) -> None:
        use = found[path]
        use["last_active_at"] = max(at, use["last_active_at"] or at)

    for row in known.rows:
        name, tree = row.get("session"), row.get("work_tree")
        age, created = row.get("age_seconds"), row.get("created_at")
        at = now - age if isinstance(age, (int, float)) else created if isinstance(created, (int, float)) else None
        inside = places(None, row.get("cwd"))
        for path in inside | places(name, tree.get("path") if isinstance(tree, Mapping) else None):
            if row.get("live"):
                session = {
                    "session": name,
                    "state": row.get("state"),
                    "attached": bool(row.get("attached")),
                    "exited": bool(row.get("exited")),
                    "inside": path in inside,
                }
                found[path]["sessions"].append(session)
            if at is not None:
                active(path, at)
    for name, where, seen in known.left:
        for path in places(name, where):
            active(path, seen)
    for where, written in known.worked:
        for path in places(None, where):
            active(path, written)
    for folder, written in known.transcripts:
        holder = _holder(folder, by_folder, "-")
        if holder is not None:
            active(folders[holder], written)
    for tree in trees:
        lane = next((lane for lane in known.lanes if lane.holds(repo, tree.get("branch"))), None)
        if lane is not None:
            found[str(tree["path"])]["lead"] = lane.run
    return found


def lead_lanes(runs: Iterable[Mapping], steps_of: Callable[[str], Iterable[Mapping]]) -> list[Lane]:
    """The branches of the open LEAD runs: every one a run names after itself (`lead/runs.py` `branch_for`), each
    step's recorded branch, and the branch the run lands on."""
    lanes: list[Lane] = []
    for run in runs:
        run_id, repo = str(run["id"]), run.get("repo")
        label = f"{run_id} ({run['title']})" if run.get("title") else run_id
        lanes.append(Lane(repo, branch_for(run_id, ""), label, below=True))
        named = {run.get("base"), *(step.get("branch") for step in steps_of(run_id))}
        lanes += [Lane(repo, branch, label) for branch in sorted(b for b in named if isinstance(b, str) and b)]
    return lanes


class TreeUse:
    """What the plugin's context carries (`plugin_context.py`). The plugins are built before the handler that knows
    the answers, so the handler binds its reader here later."""

    def __init__(self) -> None:
        self._read: Callable[[], Known] | None = None

    def bind(self, read: Callable[[], Known]) -> None:
        self._read = read

    def __call__(self, repo: str, trees: list[Tree]) -> dict[str, dict] | None:
        return uses(repo, trees, self._read(), time.time()) if self._read is not None else None
