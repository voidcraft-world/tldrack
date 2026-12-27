"""How the bridge starts its own Python: never from the directory it is started in.

`python -m <module>` puts the working directory FIRST on `sys.path`, ahead of the standard library. The bridge
is started from the operator's project (README § Quickstart: `cd` there, then `tldrack up`), and its children
inherit that directory. So a `json.py` or a `click.py` at the root of whatever was cloned there ran inside the
bridge: before any guard existed, with the operator's account, and outside the sandbox of the agent that may
have written it. An innocent project with a `queue.py` stopped the bridge from starting for the same reason.

`-I` (isolated mode) leaves the working directory, `PYTHONPATH` and the user site off `sys.path`; the package
is still found, because it is installed in the environment of the interpreter that is running. Every launch of
this package by module name goes through `own_python`. A script named by its path needs nothing: Python puts the
script's own directory first there, not the caller's.

Stdlib only.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping, Sequence


def own_python(module: str, *args: str, python: str | None = None) -> list[str]:
    """The argv that runs `module` of this install, whatever directory it starts in. Pure."""
    return [python or sys.executable, "-I", "-m", module, *args]


def restart_argv(python: str, orig_argv: Sequence[str], environ: Mapping[str, str] | None = None) -> list[str]:
    """This process's own command line, to run again in its place, isolated if it was not.

    A bridge that an older version started runs as `python -m tldrack.main`, and an update restarts it in place:
    without this it would keep the working directory on its path until somebody stopped it by hand. One started
    with `PYTHONPATH` set is left as it was: that caller said where the package is, and `-I` would lose it.
    Pure."""
    given = list(orig_argv[1:])
    if given[:1] == ["-m"] and not (os.environ if environ is None else environ).get("PYTHONPATH"):
        given.insert(0, "-I")
    return [python, *given]
