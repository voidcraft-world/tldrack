"""How the bridge starts a short command, one that reads something and is over: without copying the bridge.

WHY NOT A PLAIN `subprocess.run`. A busy rack asks tmux, git and ps hundreds of times a minute. By default Python starts a child
on a Mac by forking, and a fork copies the page tables of the whole process and makes every page that is used next fault once:
in one of 400 MB, which a bridge in daily use holds, 15 ms of CPU for each start. It holds the interpreter for 4 of them, so
every other answer waits too. `posix_spawn` starts the child without the copy, under 1 ms at any size. Python takes it only when
all of this holds, and `run_short` sees to it:

- the program is named by its path. It is looked up at each call, on the PATH the child is given, as Python does itself: a tmux
  installed or moved later is found, and a missing one raises the same `FileNotFoundError`;
- `close_fds` is off. Python opens every file and socket close-on-exec (PEP 446), so the child gets none of them;
- there is no `cwd`, `start_new_session`, `preexec_fn` or `pass_fds`. So `run_short` takes none of these.

On a machine where Python has no `posix_spawn` it forks as before.

ONLY WHAT IS SOON OVER AND LEAVES NOTHING RUNNING. A Mac makes a pipe or accepts a connection first and marks it close-on-exec
after, so a child started by another thread in between holds it until it exits. A command that takes milliseconds gives it back
at once. One that takes a second kept 19 of 20,000 other commands waiting that second for the end of their output (measured), and
a server it left behind would keep it for good. So a network call, a hook, an agent's CLI, `tmux new-session` and every
long-lived child close what they inherit: they are run with `subprocess`, where they are decided. So is what crosses a security
boundary (`review_sandbox.py`, `review_evidence.py`), and what changes a session.

WHY NO LONG-LIVED TMUX CLIENT. A control-mode client (`tmux -C`) would save the rest of a start, a few ms per listing. For that
it would be one more process that has to be kept alive, hidden from the attached counts and replaced when tmux goes away.

What a failure means is the caller's: this raises what `subprocess.run` raises. A plugin cannot import the bridge, so the two
arguments that matter are copied, with a pointer here, where one starts such commands: `worktree`'s `short_commands.py`,
`agent-canvas`'s `tmux.py`, `devices`'s `sessions.py`.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Mapping, Sequence


def run_short(
    argv: Sequence[str], *, timeout: float | None, env: Mapping[str, str] | None = None, errors: str | None = None
) -> subprocess.CompletedProcess[str]:
    """What `argv` answered, as text, whatever its exit status. `env` replaces the child's environment outright."""
    return subprocess.run(
        argv,
        executable=_program(argv[0], env),
        close_fds=False,
        capture_output=True,
        text=True,
        errors=errors,
        timeout=timeout,
        check=False,
        env=env,
    )


def read_bounded(
    argv: Sequence[str], *, given: bytes, most: int, timeout: float, env: Mapping[str, str] | None = None
) -> bytes | None:
    """What `argv` answered to `given` on its input, or None: it is not there, failed, was not over after `timeout` seconds, or said
    more than `most` bytes, of which no more is held. For a command whose answer has no natural end, started as `run_short` does."""
    try:
        with (
            tempfile.TemporaryFile() as asked
        ):  # not a pipe: a child that answers before it read all would block on us, and we on it
            asked.write(given)
            asked.seek(0)
            with subprocess.Popen(
                argv,
                executable=_program(argv[0], env),
                close_fds=False,
                stdin=asked,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=env,
            ) as child:
                assert child.stdout is not None
                timer = threading.Timer(timeout, child.kill)
                timer.start()
                try:
                    said = child.stdout.read(most + 1)
                    if len(said) > most:
                        child.kill()
                    child.wait()
                finally:
                    timer.cancel()
    except OSError:
        return None
    return said if child.returncode == 0 and len(said) <= most else None


def _program(name: str, env: Mapping[str, str] | None) -> str:
    return shutil.which(name, path=os.pathsep.join(os.get_exec_path(env))) or name


def read_tmux(*arguments: str, timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    """What `tmux <arguments>` answered."""
    return run_short(["tmux", *arguments], timeout=timeout)
