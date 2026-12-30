"""Which commands of this plugin are started without copying the bridge, and how.

Why, and what may be started so (only what is soon over and leaves nothing running): owned by
bridge/tldrack/short_commands.py, see the note there. This is its declared copy, because `scripts/wt` runs this package under a
bare Python where the bridge cannot be imported (`row_store.py`).
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Mapping, Sequence
from typing import Any

#: The reads the background sweeps and the polled routes repeat. Not here on purpose: what talks to a remote, what writes, what
#: reads whole histories (`log`, `diff`, `patch-id`), and `tmux new-session`, which can leave a tmux server running.
#: `status` leaves a process behind only where the operator set `core.fsmonitor`: the first one in a tree starts git's monitor.
SHORT_READS = {
    "git": frozenset({"status", "for-each-ref", "merge-base", "rev-list", "rev-parse", "show-ref", "symbolic-ref"}),
    "tmux": frozenset({"capture-pane", "display-message", "has-session"}),
}
#: git's own options that take the next word.
GIT_TAKES_A_WORD = frozenset({"-C", "-c"})


def is_short_read(command: Sequence[str]) -> bool:
    """Whether the verb of `command` is one of `SHORT_READS`. Pure."""
    verbs = SHORT_READS.get(command[0], frozenset())
    words = iter(command[1:])
    for word in words:
        if word in GIT_TAKES_A_WORD:
            next(words, None)
        elif not word.startswith("-"):
            return word in verbs
    return False


def without_a_fork(command: Sequence[str], env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """The arguments of `subprocess.run` that start `command` with `posix_spawn`: only with no `cwd` beside them."""
    path = os.pathsep.join(os.get_exec_path(env))
    return {"executable": shutil.which(command[0], path=path) or command[0], "close_fds": False}
