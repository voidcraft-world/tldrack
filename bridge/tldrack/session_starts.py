"""Which session names are being started, so that nobody takes a name for free while an agent begins under it.

A route that starts a session looks whether its name is free, forgets what every store holds under it, and then runs tmux.
Two starts of one name can both find it free. tmux refuses the second, but by then that one has forgotten the first one's
state, star, label and transcript binding. Two rules prevent it:

- `claim`: the bridge's own routes hold the name from before they look until tmux answered. A second one is told no, and
  touches nothing.
- `counts`: a listing of tmux says that a name is free only if no start of THAT name could have landed after it was read. A
  plugin starts its sessions itself, and the bridge sees only that it asked for the command (`began`), so such a start
  counts as unfinished for `UNSEEN_START_SECONDS`.

A rename or a kill moves names too: owned by `session_records.py` § A LISTING IS EVIDENCE — see the note there.
"""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Callable, Iterator

#: How old the tmux listing of AUTO's pick may be and still answer the name check of its own request (`main.py`
#: `picked_sessions`). No listing is used for longer, so a start that ended before that can void nothing.
PICK_LISTING_SECONDS = 0.5
#: As long as any route lets tmux take for one `new-session`.
UNSEEN_START_SECONDS = 15.0


class SessionStarts:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._held: set[str] = set()
        #: name → a listing read before this time says nothing about it.
        self._unsure_until: dict[str, float] = {}

    @contextlib.contextmanager
    def claim(self, name: str) -> Iterator[bool]:
        """Hold `name` while a session starts under it. Yields False, and holds nothing, when another start has it."""
        with self._lock:
            mine = name not in self._held
            self._held.add(name)
        try:
            yield mine
        finally:
            if mine:
                with self._lock:
                    self._held.discard(name)
                    self._note(name, self._clock())

    def began(self, name: str) -> None:
        """A command that starts `name` was handed out. Under a claim, the claim's end replaces this."""
        with self._lock:
            self._note(name, self._clock() + UNSEEN_START_SECONDS)

    def counts(self, name: str, read_at: float) -> bool:
        """Can a listing that was begun at `read_at` still say that `name` is free?"""
        with self._lock:
            until = self._unsure_until.get(name)
            return until is None or read_at > until

    def _note(self, name: str, until: float) -> None:
        now = self._clock()
        self._unsure_until = {one: at for one, at in self._unsure_until.items() if now - at <= PICK_LISTING_SECONDS}
        self._unsure_until[name] = until
