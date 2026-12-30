"""The dirty tier: `git status` per worktree, swept OFF every request thread and
shared by `GET /state` and the harbor.

── Why it exists ──────────────────────────────────────
`/state` used to run `git status --porcelain` for every managed worktree inline,
on the request thread, each time its 4 s cache lapsed. With dozens of trees at
100–400 ms apiece (the untracked-file scan is nearly all of it: `-uno` is
~10 ms) every recompute took 4–5 s — so EVERY poll, not just the first, outran
its client: the rack's 2.5 s `STATE_TIMEOUT_MS` and a batch launcher's 3 s
health check both read a healthy bridge as down. The harbor ran the same sweep a
second time on its own thread.

── The contract ─────────────────────────────────────────────────────────────
- `read(paths)` never runs git. It answers what a sweep last saw, `None` for a
  path no sweep has reached ("unknown, never clean" — the harbor's rule) or
  whose clean answer has expired (§ A quiet tree waits), and starts ONE
  background sweep when one is due. `on_swept` fires each time that
  background work lands a pass, so a cache holding the old answers can drop them.
- `sweep_if_due(paths)` runs one pass INLINE, for a caller that is already off
  the request thread (the harbor runner), and hands what the pass did not reach
  to the background. It never waits on a sweep in flight — it answers the last
  map and lets that one land. Its caller draws every tree for the operator, so
  for `LOOKED_SECONDS` after it no tree is put off.
- `asking(path)` is for a caller that reads one tree's status itself: it hands
  back the function to give the answer to, and that tree needs no sweep.
- One sweep at a time, whoever asked. The clock is read through a callable so a
  test's fake clock reaches it.

── A sweep carries on where the last one stopped ──────────────────────────────
One pass has one budget, and a repository can hold more trees than a budget
covers (233 trees at 0.25–0.7 s each against 15 s, 2026-12-28). Every pass used to
walk the same list from the top, and to write `None` over every tree it did not
reach: the first few dozen were read for ever, the rest read CHECKING for ever,
and CLEANUP offered 18 of 230 landed trees. So each path keeps its own answer and
the time it was read, and a pass takes the paths whose answer is due, one never
read before all of them, in the order of the next section. An answer stays until its tree is read
again, and `ages` says how old it is: every verb that removes something reads its
tree afresh, so an old answer can only offer a removal, never make one.

- While a tree has no answer the next pass starts at once: the first round over a
  large repository takes as long as its reads take, not that plus the rests.
- A pass that starts before the rest is over reads the trees that asked for it and no
  other (`_wanted`): a new one, or one somebody now needs (the next section). The rest
  goes on, so the look at the others comes when it would have.
- Once every tree has one, a pass is followed by a rest of `ttl`, or of
  `REST_FACTOR` times what the pass took, whichever is longer. A small repository
  refreshes every `ttl` as before; a large one spends a tenth of the time on it,
  not half. So a faster machine looks more often: 250 trees in use at 2 s a look are
  read about every 25 s, at 5 s a look about every 50 s. That is no fault: only a look
  finds an edit. "What the pass took" is what it would have taken with the quiet trees
  in it: a tree in use is read as often as if none was put off, and the reads of
  the quiet ones are saved, not spent on the others.

── A quiet tree waits until somebody looks ────────────────────────────────────
Most trees of a large repository are finished or parked, and reading them in turn
was nearly all the sweep did. A tree is QUIET when all of these hold (`_quiet`):

- its last answer was read `SIGHTING_SECONDS` or more after a session was last seen
  in it (`seen_live`), so the last edits of a session that left are in that answer;
- git has changed nothing in it since that answer, nor for `QUIET_SECONDS`.

The sweep puts a quiet tree off for as long as it stays quiet. No stat shows an
edit in place (the last section), so an old answer proves nothing about now: a
CLEAN one older than `CLEAN_SECONDS` reads as None, "unknown", and has no age. A dirty
one stays, because it can only hold a removal back.

A tree that is put off is asked at once, without the rest, when a session is seen in it,
however young its answer. So is every one whose answer is past that limit when somebody
looks at all of them (`sweep_if_due`); a younger one has its turn. When git was used in
one, the next pass takes it. If the host cannot say where the sessions are (`seen_live`
answers None), no tree is quiet and all are read in turn.

── Which tree goes first ──────────────────────────────────────────────────────
Two queues, one path from each in turn (`_order`): the trees in use, and the ones that
have waited longest. In use is the wait since the last answer over how long nobody has
used git in the tree (`git_used_at`), so an agent's tree is read every pass and one left
alone for a week seldom. The second queue is why trees in constant use never starve the
rest. The order only says who goes first among the trees that are not put off.

── Why no tree is ever taken for unchanged ───────────────────────────────────
The tempting shortcut is to go on calling a tree clean while its HEAD, index and
directory have not moved since it was read. It is wrong: saving a file in place changes the FILE's
mtime and nothing else — not HEAD, not the index, not one directory's mtime. The
only stat that catches every edit is a stat of every file, which is what
`git status` already does. `tests/test_dirty.py` holds the counter-example.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

#: A sweep: `(paths, budget_seconds) -> {path: dirty | None}` — `branches.dirty_sweep`. A path it did not
#: reach is ABSENT; one it asked and git could not answer for is None.
Sweep = Callable[[list[str], float], dict]

#: How long the tier rests after a pass, in lengths of that pass (the module's note).
REST_FACTOR = 9.0

#: A tree git was used in since its last answer counts as having waited this long, and so does one with no answer.
UNANSWERED_WAIT_SECONDS = 86_400.0
IDLE_FLOOR_SECONDS = 60.0
IDLE_CAP_SECONDS = 7 * 86_400.0

#: Git has changed nothing in a quiet tree for this long.
QUIET_SECONDS = 1_800.0
#: How long the clean answer of a tree that is put off is still given: about one round of a large repository.
CLEAN_SECONDS = 600.0
#: How far apart two looks at the sessions may be, and so how long after the last sight of one it may still have saved.
SIGHTING_SECONDS = 60.0
#: How long after a look at every tree none is put off. The REPO view asks every few seconds while it is open.
LOOKED_SECONDS = 60.0

#: What a commit, a checkout, a merge or a `git add` rewrites in a tree's own git directory.
GIT_USE_FILES = ("index", "HEAD", "logs/HEAD")


class _Answer(NamedTuple):
    dirty: bool | None
    at: float
    #: `git_used_at` just before the tree was read.
    used_at: float
    #: When the read began, by the wall clock, which is the one a session's sighting has.
    began: float


def git_used_at(path: str) -> float:
    """When git last changed something in this tree (epoch seconds), read without a fork. 0.0 when it cannot be read."""
    git = Path(path, ".git")
    try:
        if git.is_file():
            git = Path(path, git.read_text(encoding="utf-8").partition("gitdir:")[2].strip())
    except (OSError, UnicodeError):
        return 0.0
    newest = 0.0
    for name in GIT_USE_FILES:
        try:
            newest = max(newest, (git / name).stat().st_mtime)
        except OSError:
            continue
    return newest


class DirtyTier:
    def __init__(
        self,
        *,
        sweep: Callable[[], Sweep],
        ttl_seconds: float,
        budget_seconds: float,
        start_thread: Callable[[Callable[[], None]], None],
        clock: Callable[[], float],
        on_swept: Callable[[], None] | None = None,
        log: Callable[[str], None] | None = None,
        used_at: Callable[[str], float] = git_used_at,
        wall: Callable[[], float] = time.time,
        seen_live: Callable[[list[str]], dict[str, float] | None] = lambda _paths: None,
    ) -> None:
        # `sweep` is a getter, not the function: tests monkeypatch
        # `worktree.branches.dirty_sweep` after the plugin is built.
        self._sweep = sweep
        self._ttl = ttl_seconds
        self._budget = budget_seconds
        self._start_thread = start_thread
        self._clock = clock
        self._on_swept = on_swept
        self._log = log
        self._used_at = used_at
        self._wall = wall
        #: When a live session was last seen in each path (epoch seconds; absent: never), or None: the host cannot say.
        self._seen_live = seen_live
        self._lock = threading.Lock()
        #: A path no sweep reached is not in it.
        self._answers: dict[str, _Answer] = {}
        #: No pass before this, unless a path has no answer at all.
        self._rest_until: float | None = None
        self._turn_first = False
        self._running = False
        #: The paths a pass left out as quiet and nobody has read since.
        self._put_off: set[str] = set()
        self._looked_at: float | None = None

    def read(self, paths: list[str]) -> dict[str, bool | None]:
        """The last answer for `paths`; kicks a background sweep when it is due."""
        with self._lock:
            answer = self._known(paths)
            start = self._claim_if_due(paths)
        if start:
            self._start(paths)
        return answer

    def sweep_if_due(self, paths: list[str]) -> dict[str, bool | None]:
        """`read`, but the first due pass runs here, on the caller's (background) thread."""
        with self._lock:
            self._looked_at = self._clock()
            start = self._claim_if_due(paths)
        if start:
            reached = self._pass(paths)
            with self._lock:
                more = reached and bool(self._wanted(paths))
                self._running = more
            if more:
                self._start(paths)
        with self._lock:
            return self._known(paths)

    def ages(self, paths: list[str]) -> dict[str, float | None]:
        """How many seconds ago each path was read; None for one with no answer to give: unread, or expired."""
        with self._lock:
            now = self._clock()
            return {
                path: None if (seen := self._answers.get(path)) is None or self._expired(path) else now - seen.at
                for path in paths
            }

    def asking(self, path: str) -> Callable[[bool | None], None]:
        """Call before reading `path`'s status, and hand what comes back the answer. None is no answer: nothing changes."""
        used_at, began = self._used_at(path), self._wall()

        def answered(dirty: bool | None) -> None:
            if dirty is None:
                return
            with self._lock:
                self._answers = {**self._answers, path: _Answer(dirty, self._clock(), used_at, began)}
                self._put_off = self._put_off - {path}

        return answered

    def _known(self, paths: list[str]) -> dict[str, bool | None]:
        return {path: None if (seen := self._answers.get(path)) is None or self._expired(path) else seen.dirty for path in paths}

    def _overlong(self, path: str) -> bool:
        """Put off, and its last answer is older than one may be and still call a tree clean."""
        return path in self._put_off and self._clock() - self._answers[path].at >= CLEAN_SECONDS

    def _expired(self, path: str) -> bool:
        return self._overlong(path) and self._answers[path].dirty is False

    def _looked(self) -> bool:
        return self._looked_at is not None and self._clock() - self._looked_at < LOOKED_SECONDS

    def _wanted(self, paths: list[str]) -> list[str]:
        """The paths to ask at once: those with no answer, and those put off that somebody now needs."""
        waiting = [path for path in paths if path in self._put_off]
        seen = (self._seen_live(waiting) if waiting else None) or {}
        looked = self._looked()
        return [
            path
            for path in paths
            if path not in self._answers
            or (path in self._put_off and ((looked and self._overlong(path)) or self._lived_in(path, seen)))
        ]

    def _rested(self) -> bool:
        return self._rest_until is None or self._clock() >= self._rest_until

    def _lived_in(self, path: str, seen: dict[str, float]) -> bool:
        """May a session have changed `path` after its last answer was read?"""
        return path in seen and seen[path] + SIGHTING_SECONDS > self._answers[path].began

    def _quiet(self, due: list[str], used: dict[str, float]) -> set[str]:
        """Which of `due` can wait until somebody looks (the module's note)."""
        seen = None if self._looked() else self._seen_live(due)
        if seen is None:
            return set()
        still = self._wall() - QUIET_SECONDS
        return {
            path
            for path in due
            if (answer := self._answers.get(path)) is not None
            and answer.dirty is not None
            and answer.used_at == used[path]
            and 0.0 < used[path] <= still
            and not self._lived_in(path, seen)
        }

    def _due(self, paths: list[str]) -> list[str]:
        now = self._clock()
        return [path for path in paths if path not in self._answers or now - self._answers[path].at >= self._ttl]

    def _overdue(self, path: str, used_at: float) -> float:
        answer = self._answers.get(path)
        settled = answer is not None and answer.used_at == used_at
        waited = self._clock() - answer.at if answer is not None and settled else UNANSWERED_WAIT_SECONDS
        idle = min(IDLE_CAP_SECONDS, max(0.0, self._wall() - used_at))
        return waited / (IDLE_FLOOR_SECONDS + idle)

    def _order(self, due: list[str], used: dict[str, float]) -> list[str]:
        """Every path with no answer to give, then the rest; in each half the module note's two queues. Which queue leads
        alternates, so a pass that reaches a single tree still serves both."""
        in_use = sorted(due, key=lambda path: self._overdue(path, used[path]), reverse=True)
        by_turn = sorted(due, key=lambda path: self._answers[path].at if path in self._answers else float("-inf"))
        queues = (by_turn, in_use) if self._turn_first else (in_use, by_turn)
        self._turn_first = not self._turn_first
        mixed = dict.fromkeys(path for pair in zip(*queues, strict=True) for path in pair)
        return sorted(mixed, key=lambda path: path in self._answers and path not in self._put_off)

    def _claim_if_due(self, paths: list[str]) -> bool:
        if self._running:
            return False
        if not (self._due(paths) if self._rested() else self._wanted(paths)):
            return False
        self._running = True
        return True

    def _start(self, paths: list[str]) -> None:
        """Hand the claimed slot to a background thread."""
        try:
            self._start_thread(lambda: self._run(list(paths)))
        except Exception:  # noqa: BLE001 — thread exhaustion: stay readable, retry next read
            with self._lock:
                self._running = False

    def _run(self, paths: list[str]) -> None:
        """Passes until every path has an answer. One that reaches nothing ends the run, so a sweep
        that cannot work costs one pass per rest, never a spin."""
        more = True
        while more:
            reached = self._pass(paths)
            with self._lock:
                more = reached and bool(self._wanted(paths))
                self._running = more
            if self._on_swept:
                self._on_swept()

    def _pass(self, paths: list[str]) -> bool:
        """One sweep under one budget. True when it reached at least one path."""
        started, began = self._clock(), self._wall()
        with self._lock:
            rested = self._rested()
            listed_due = self._due(paths) if rested else self._wanted(paths)
        used = {path: self._used_at(path) for path in listed_due}
        with self._lock:
            quiet = self._quiet(listed_due, used)
            self._put_off = self._put_off | quiet
            due = [path for path in listed_due if path not in quiet]
            order = self._order(due, used)
        try:
            result = self._sweep()(order, self._budget) if order else {}
        except Exception as exc:  # noqa: BLE001 — a crashed sweep must not wedge the slot
            result = {}
            if self._log:
                self._log(f"  worktree: dirty sweep failed — {type(exc).__name__}: {exc}")
        with self._lock:
            # Stamped at the END: a slow sweep is not immediately due again.
            now = self._clock()
            listed = set(paths)
            # A tree git no longer lists is forgotten, or a repository that makes and drops hundreds keeps
            # them all; a re-created one at the same path must start unknown. Not before its answer is due:
            # `/state` and the harbor list the trees seconds apart, and one must not undo the other's read.
            kept = {path: seen for path, seen in self._answers.items() if path in listed or now - seen.at < self._ttl}
            # An answer somebody else read meanwhile (`asking`) is newer than this pass's.
            read = [path for path in due if path in result]
            reached = {
                path: _Answer(result[path], now, used[path], began)
                for path in read
                if path not in kept or kept[path].began <= began
            }
            # A pass that reached nothing (it crashed) is retried after a rest, not at once.
            failed = {} if read else {path: _Answer(None, now, used[path], began) for path in due if path not in kept}
            self._answers = {**kept, **failed, **reached}
            self._put_off = (self._put_off & self._answers.keys()) - set(read)
            took = now - started
            with_quiet = min(self._budget, took * len(listed_due) / len(read)) if quiet and read else took
            if rested or self._rest_until is None:
                self._rest_until = now + max(self._ttl, REST_FACTOR * max(took, with_quiet))
            else:
                self._rest_until = max(self._rest_until, now + REST_FACTOR * took)
        return bool(read)
