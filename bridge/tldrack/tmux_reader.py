"""How the bridge asks tmux a question: one short `tmux` command, started without copying the bridge.

WHY NOT A PLAIN `subprocess.run`. Every `/snapshot`, every pushed frame and every look of the LEAD watcher lists tmux, so a busy
rack does it hundreds of times a minute. By default Python starts a child on a Mac by forking, and a fork copies the page tables
of the whole process: 0.5 ms of CPU in a small one, 4 ms in one of 300 MB, and a bridge in daily use was over 400 MB. It holds the
interpreter meanwhile, so every other answer waits too. `posix_spawn` starts the child without the copy, about 0.2 ms at any size.
Python takes it only when both hold, and each is set here:

- the program is named by its path. It is looked up at each call, as a shell does: a tmux installed or moved later is found;
- `close_fds` is off. Nothing leaks by that: Python opens every file and socket close-on-exec (PEP 446), and the command is over
  in milliseconds. On a machine where Python has no `posix_spawn` it forks as before.

WHY NO LONG-LIVED CLIENT. A control-mode client (`tmux -C`) would save the rest of a start, a few ms per listing. For that it
would be one more process that has to be kept alive, hidden from the attached counts and replaced when tmux goes away.

ONLY READS. A command that changes a session is run where it is decided, never through here. What a failure means is the
caller's (`snapshot.py`): this raises what `subprocess.run` raises, `FileNotFoundError` for no tmux included.
"""

from __future__ import annotations

import shutil
import subprocess


def read_tmux(*arguments: str, timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    """What `tmux <arguments>` answered, whatever its exit status."""
    return subprocess.run(
        ["tmux", *arguments],
        executable=shutil.which("tmux") or "tmux",
        close_fds=False,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
