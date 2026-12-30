"""What one `GET /lead/state` may reuse, and what no read of it may.

The route is asked every 4 s by each open page. What cost most was one question asked again and again inside ONE answer: which
mirrored plan a run follows. It was asked twice for each run, and each time the path of every plan in the mirror was
resolved on the disk anew. 14 runs over 40 plans were near 1,800 resolved paths for each answer. Each run's steps, with
their briefs, were read twice as well.

── THE POLICY ────────────────────────────────────────────────────────────
ONE ANSWER READS EACH THING ONCE, AND THE NEXT ANSWER READS IT AGAIN. Nothing here outlives a request, so nothing can be
stale, hold memory or need a limit. What is shared inside one answer:

- a repository's task groups (`Once` over service.py `_groups`);
- the plan a run follows (plans.py `PlanLook`), by `step_limit` and by plan_link.py `annotate`, so both speak of one push;
- a run's steps, by its workers' overlays and by its own list.

WHY NOTHING IS KEPT BETWEEN ANSWERS. That needs a revision that moves with every input, and these have none:

| Input | Owner | Why it is read each time |
|---|---|---|
| a worker or a lead alive | the snapshot's rows | tmux says so, and a pane may die at any moment |
| `pr_url`, `ci`, a merge | the worktree plugin's groups | its own poll moves them |
| an event unheard, its `age` | `lead_events`, the clock | the clock moves it |
| a withdrawn or a deferred decision | inbox.py | it ends by the clock alone |
| a review pending, `wait_over`, stale | reviews.py | it ends by the clock, or by a commit |
| which file a path means | the disk | a link or a folder may move with no push |
| steps, hold, scope, merge setting | `rack.sqlite` | has one, but what is left of their cost is small |

No `ETag` either (revalidate.py). This answer is `no-store`: it holds the operator's decisions, and a browser that may not
keep an answer never asks whether it changed.

Which of these changes the bridge tells the pages of at once: owned by lead/shown.py — see the note there.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable
from typing import Generic, TypeVar

Key = TypeVar("Key", bound=Hashable)
Value = TypeVar("Value")


class Once(Generic[Key, Value]):
    """A read made once per key in one pass (an answer, a tick). Make a new one for each pass and never keep it."""

    def __init__(self, read: Callable[[Key], Value]) -> None:
        self._read = read
        self._seen: dict[Key, Value] = {}

    def __call__(self, key: Key) -> Value:
        if key not in self._seen:
            self._seen[key] = self._read(key)
        return self._seen[key]
