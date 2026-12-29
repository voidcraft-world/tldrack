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

WHEN A LEAD RUN NEEDS A BRANCH. An open run holds every branch it names. A change step that is closed with proof its
PR merged (`lead/close.py` § MERGE EVIDENCE) is finished work under an open run: `lead_closed_at` says when it closed,
and the plugin decides how long after that the tree stays. The lead may still read it, so for these trees alone the
end of each live session's transcript is read too, and a line that names the tree dates it (`last_active_at`). A line
that names many trees is a listing (`git worktree list`), not a use, and dates none.

WHERE SESSIONS WERE SEEN (`seen_live`) is the cheap half of the first question, for a caller that asks at every poll: the
plugin's dirty tier (`plugins/worktree/worktree/dirty.py` § A quiet tree waits). It builds no snapshot. Each one that is
built anyway leaves the places its live sessions stand and act in (`saw`), with the time, and a place is kept after its
session has gone. A session's name is no witness here: it says whom a cleanup ends, not where files change.

NOT KNOWN IS NOT NO. `TreeUse` answers None until the handler has bound it, and an error passes through: the caller keeps
every tree it could not ask about.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache

from tldrack.lead.close import merge_proof
from tldrack.lead.runs import branch_for

#: No snapshot for this long, and nobody knows where the sessions are now. The dirty tier's `SIGHTING_SECONDS` is the same number.
SIGHTING_SECONDS = 60.0
#: The places remembered, the longest unseen dropped first.
PLACES_MAX = 4_096

#: One tree the plugin asks about: `{path, branch, session}`.
Tree = Mapping[str, str | None]

#: How much of a transcript's start, and of its end, is read for the directories it names.
TRANSCRIPT_END_BYTES = 65_536
TRANSCRIPT_CWD = re.compile(rb'"cwd":\s*("(?:[^"\\]|\\.)*")')

#: How much of the end of a live session's transcript is read for the trees it names.
MENTION_TAIL_BYTES = 4 * 1024 * 1024
#: A line naming more trees than this lists them; it does not work in them.
MENTIONED_TREES_MAX = 6
TRANSCRIPT_STAMP = re.compile(rb'"timestamp":\s*"(\d{4}-\d\d-\d\dT[0-9:.]+)Z"')


@dataclass(frozen=True)
class Lane:
    """A branch an open LEAD run still needs. `repo` None is the plugin's default repository, so it matches any."""

    repo: str | None
    #: The exact branch, or, with `below`, every branch whose name starts with it.
    branch: str
    run: str
    below: bool = False
    #: When the step that owns `branch` closed, its PR proven merged. None: the run still needs the branch.
    closed_at: float | None = None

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
    #: The transcript of each live session, read only when a finished step's tree is asked about.
    talking: list[str] = field(default_factory=list)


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


@lru_cache(maxsize=256)
def _named_in(path: str, size: int, _written: int, folder: str, names: frozenset[str]) -> dict[str, float]:
    """`{name: when a line last named it}` near a transcript's end, for the trees called `names` in a directory called
    `folder`. A line with no time of its own is skipped. Kept until the file is written again."""
    named: dict[str, float] = {}
    tree = re.compile(rb"/" + re.escape(folder.encode()) + rb"/([A-Za-z0-9_-][A-Za-z0-9._-]*)")
    with open(path, "rb") as handle:
        handle.seek(max(0, size - MENTION_TAIL_BYTES))
        for line in handle.read(MENTION_TAIL_BYTES).split(b"\n"):
            found = names & {name.rstrip(b".").decode() for name in tree.findall(line)}
            stamp = TRANSCRIPT_STAMP.search(line) if 0 < len(found) <= MENTIONED_TREES_MAX else None
            if stamp is None:
                continue
            at = datetime.fromisoformat(stamp[1].decode()[:19] + "+00:00").timestamp()
            for name in found:
                named[name] = max(at, named.get(name, at))
    return named


def mentioned(wanted: list[str], trees: Iterable[str], transcripts: Iterable[str]) -> dict[str, float]:
    """`{path: when a live session last named it}` for the `wanted` ones of `trees`. An unreadable transcript raises: a
    tree is never called unmentioned because nobody could look."""
    found: dict[str, float] = {}
    beside: dict[str, set[str]] = {}
    for path in trees if wanted else ():
        parent, name = os.path.split(path.rstrip("/"))
        beside.setdefault(parent, set()).add(name)
    for file in transcripts if wanted else ():
        stat = os.stat(file)
        for parent, names in beside.items():
            named = _named_in(file, stat.st_size, stat.st_mtime_ns, os.path.basename(parent), frozenset(names))
            for path in wanted:
                at = named.get(os.path.basename(path.rstrip("/"))) if os.path.dirname(path.rstrip("/")) == parent else None
                if at is not None:
                    found[path] = max(at, found.get(path, at))
    return found


def _holder(place: str, keys: list[str], separator: str) -> str | None:
    """The longest of `keys` that is `place` or holds it. `keys` come longest first."""
    return next((key for key in keys if place == key or place.startswith(key + separator)), None)


def uses(repo: str, trees: list[Tree], known: Known, now: float) -> dict[str, dict]:
    """`{path: {sessions: [{session, state, attached, exited, inside}], last_active_at, lead, lead_closed_at}}` for
    every tree. `inside` is the working directory's word alone: a session that only acts in the tree from elsewhere is
    not in it. Pure but for `realpath` (`/tmp` is `/private/tmp` on macOS, and either side may be spelled the other way)
    and `mentioned`."""
    found: dict[str, dict] = {
        str(t["path"]): {"sessions": [], "last_active_at": None, "lead": None, "lead_closed_at": None} for t in trees
    }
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
        held = [lane for lane in known.lanes if lane.holds(repo, tree.get("branch"))]
        if held:
            found[str(tree["path"])].update(lead=held[0].run, lead_closed_at=finished_at(held))
    finished = [path for path, use in found.items() if use["lead_closed_at"] is not None]
    for path, at in mentioned(finished, found, known.talking).items():
        active(path, at)
    return found


def finished_at(held: list[Lane]) -> float | None:
    """When the last step that owns a branch closed, or None while any lane still needs it. The run's own name pattern
    (`below`) covers its closed steps too, so it holds a branch only when no step of that run names it."""
    steps = [lane for lane in held if not lane.below]
    closed = [lane.closed_at for lane in steps if lane.closed_at is not None]
    patterns = {lane.run for lane in held if lane.below}
    return max(closed) if closed and len(closed) == len(steps) and patterns <= {lane.run for lane in steps} else None


def lead_lanes(runs: Iterable[Mapping], steps_of: Callable[[str], Iterable[Mapping]]) -> list[Lane]:
    """The branches of the open LEAD runs: every one a run names after itself (`lead/runs.py` `branch_for`), each
    step's recorded branch with when that step was finished, and the branch the run lands on."""
    lanes: list[Lane] = []
    for run in runs:
        run_id, repo = str(run["id"]), run.get("repo")
        label = f"{run_id} ({run['title']})" if run.get("title") else run_id
        lanes.append(Lane(repo, branch_for(run_id, ""), label, below=True))
        named = [(run.get("base"), None), *((step.get("branch"), _closed_at(step)) for step in steps_of(run_id))]
        lanes += [Lane(repo, branch, label, closed_at=at) for branch, at in named if isinstance(branch, str) and branch]
    return lanes


def _closed_at(step: Mapping) -> float | None:
    """When a change step closed with its merge proven. A step closed on an open PR, or a report, has no such proof."""
    at = step.get("closed_at")
    finished = step.get("state") == "closed" and merge_proof(step) is not None
    return float(at) if finished and isinstance(at, (int, float)) and not isinstance(at, bool) else None


class TreeUse:
    """What the plugin's context carries (`plugin_context.py`). The plugins are built before the handler that knows
    the answers, so the handler binds its reader here later."""

    def __init__(self, wall: Callable[[], float] = time.time) -> None:
        self._read: Callable[[], Known] | None = None
        self._wall = wall
        self._lock = threading.Lock()
        #: A directory a live session stood or acted in, as its row spells it, and when that was last seen.
        self._places: dict[str, float] = {}
        self._saw_at: float | None = None

    def bind(self, read: Callable[[], Known]) -> None:
        self._read = read

    def __call__(self, repo: str, trees: list[Tree]) -> dict[str, dict] | None:
        return uses(repo, trees, self._read(), time.time()) if self._read is not None else None

    def saw(self, rows: Iterable[Mapping]) -> None:
        """Every snapshot's rows, as it is built. One with no live session says nothing: a tmux that did not answer
        lists none either."""
        places = set()
        for row in rows:
            if row.get("live"):
                tree = row.get("work_tree")
                places |= {row.get("cwd"), tree.get("path") if isinstance(tree, Mapping) else None}
        found = [place for place in places if isinstance(place, str) and os.path.isabs(place)]
        if not found:
            return
        now = self._wall()
        with self._lock:
            for place in found:
                self._places.pop(place, None)
                self._places[place] = now
            while len(self._places) > PLACES_MAX:
                del self._places[next(iter(self._places))]
            self._saw_at = now

    def seen_live(self, paths: Iterable[str]) -> dict[str, float] | None:
        """`{path: when a live session was last seen in it}` (epoch seconds) for the trees at `paths`; a tree none was
        seen in is absent. None while no snapshot is recent enough to say."""
        with self._lock:
            places, saw_at = dict(self._places), self._saw_at
        if saw_at is None or self._wall() - saw_at > SIGHTING_SECONDS:
            return None
        real = {_real(path): path for path in paths}
        found: dict[str, float] = {}
        for place, at in places.items():
            # Up from the place, not over the trees: the nearest tree above it holds it, as in `_holder`.
            here = _real(place)
            while here not in real and here != (above := os.path.dirname(here)):
                here = above
            if here in real:
                found[real[here]] = max(at, found.get(real[here], at))
        return found


@lru_cache(maxsize=8192)
def _real(path: str) -> str:
    """`realpath`, once for each spelling: `seen_live` answers a poll."""
    return os.path.realpath(path)
