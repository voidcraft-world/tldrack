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
- `read(paths)` never runs git. It answers what the last sweep saw, `None` for a
  path no sweep has reached ("unknown, never clean" — the harbor's rule), and
  starts ONE background sweep when the answer is older than `ttl_seconds` or a
  path is new to it. `on_swept` fires when that background sweep lands, so a
  cache holding the old answer can drop it.
- `sweep_if_due(paths)` is the same sweep run INLINE, for a caller that is
  already off the request thread (the harbor runner). It never waits on a
  background sweep in flight — it answers the last map and lets that one land.
- One sweep at a time, whoever asked. The clock is read through a callable so a
  test's fake clock reaches it.

── A sweep the budget cuts short ────────────────────────────────────────────
A big repository's `git status` costs about half a CPU-second, so one budget reaches
a few dozen trees. A rack with 250 used to sweep the same first 35 for ever: the rest
were never answered, and the sweeping held close to half a core (measured 2026-12-28).
- **Every tree gets its turn.** Half of a sweep goes to the trees in use (`_overdue`), half
  to the ones that have waited longest whatever their use, so trees in constant use never
  starve the rest (`_order`). A path the sweep did not reach keeps its last answer.
- **It rests in proportion to its work** (`REST_PER_WORK`), so sweeping takes a tenth of
  the time at most, however many trees there are. A small rack still rests `ttl_seconds`.
- A path no sweep was ever offered is asked at once, alone.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

#: A sweep: `(paths, budget_seconds) -> {path: dirty | None}` — `branches.dirty_sweep`. It takes the paths in
#: order and leaves out the ones its budget did not reach.
Sweep = Callable[[list[str], float], dict]

REST_PER_WORK = 9.0
#: A tree with no answer, or one git was used in since its answer, counts as having waited this long.
UNANSWERED_WAIT_SECONDS = 86_400.0
IDLE_FLOOR_SECONDS = 60.0
IDLE_CAP_SECONDS = 7 * 86_400.0

#: What a commit, a checkout, a merge or a `git add` rewrites in a tree's own git directory.
GIT_USE_FILES = ("index", "HEAD", "logs/HEAD")


class _Answer(NamedTuple):
    dirty: bool | None
    at: float
    used_at: float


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
        self._lock = threading.Lock()
        self._rest_until: float | None = None
        self._answers: dict[str, _Answer] = {}
        self._offered: set[str] = set()
        self._turn_first = False
        self._running = False

    def read(self, paths: list[str]) -> dict[str, bool | None]:
        """The last answer for `paths`; kicks a background sweep when it is due."""
        with self._lock:
            answer = self._known(paths)
            due = self._claim_due(paths)
        if due:
            try:
                self._start_thread(lambda: self._run(due, background=True))
            except Exception:  # noqa: BLE001 — thread exhaustion: stay readable, retry next read
                with self._lock:
                    self._running = False
        return answer

    def sweep_if_due(self, paths: list[str]) -> dict[str, bool | None]:
        """`read`, but the due sweep runs here, on the caller's (background) thread."""
        with self._lock:
            due = self._claim_due(paths)
        if due:
            self._run(due, background=False)
        with self._lock:
            return self._known(paths)

    def _known(self, paths: list[str]) -> dict[str, bool | None]:
        return {path: self._answers[path].dirty if path in self._answers else None for path in paths}

    def _claim_due(self, paths: list[str]) -> list[str]:
        """The paths to sweep now, with the one slot claimed for them; [] when none is due or a sweep is in flight."""
        if self._running:
            return []
        rested = self._rest_until is None or self._clock() >= self._rest_until
        due = list(paths) if rested else [path for path in paths if path not in self._offered]
        self._running = bool(due)
        return due

    def _overdue(self, path: str, used_at: float) -> float:
        answer = self._answers.get(path)
        settled = answer is not None and answer.used_at == used_at
        waited = self._clock() - answer.at if answer is not None and settled else UNANSWERED_WAIT_SECONDS
        idle = min(IDLE_CAP_SECONDS, max(0.0, self._wall() - used_at))
        return waited / (IDLE_FLOOR_SECONDS + idle)

    def _order(self, paths: list[str], used: dict[str, float]) -> list[str]:
        """The two queues of the module note, one from each in turn. Which leads alternates, so a sweep that
        reaches a single tree still serves both."""
        in_use = sorted(paths, key=lambda path: self._overdue(path, used[path]), reverse=True)
        by_turn = sorted(paths, key=lambda path: self._answers[path].at if path in self._answers else float("-inf"))
        queues = (by_turn, in_use) if self._turn_first else (in_use, by_turn)
        self._turn_first = not self._turn_first
        return list(dict.fromkeys(path for pair in zip(*queues, strict=True) for path in pair))

    def _run(self, paths: list[str], *, background: bool) -> None:
        began = self._clock()
        used = {path: self._used_at(path) for path in paths}
        with self._lock:
            order = self._order(paths, used)
        try:
            result = self._sweep()(order, self._budget)
        except Exception as exc:  # noqa: BLE001 — a crashed sweep must not wedge the slot
            result = {}
            if self._log:
                self._log(f"  worktree: dirty sweep failed — {type(exc).__name__}: {exc}")
        with self._lock:
            # Stamped at the END: a slow sweep is not immediately due again.
            now = self._clock()
            whole = self._rest_until is None or began >= self._rest_until
            rest = max(self._ttl if whole else 0.0, (now - began) * REST_PER_WORK)
            self._rest_until = max(self._rest_until or now, now + rest)
            self._offered.update(paths)
            self._answers.update({path: _Answer(result[path], now, used[path]) for path in paths if path in result})
            self._running = False
        if background and self._on_swept:
            self._on_swept()
