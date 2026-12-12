"""The script runner: an agent hands the rack one Node script and gets one bounded answer back.

EXPERIMENTAL, AND OFF. A rack call's output lands in the agent's context whole; a script that makes
the calls itself and returns only what matters keeps that output out. Whether that pays is a trial
(the plan's phase 4), so nothing here is on for any install until the operator switches it on for
their own rack, and no code path defaults it on.

THE PARTS, each owning its own why:

- `cli.py`: `tldrack run FILE` or a script on stdin. It runs Node in the agent's own shell, with
  that shell's privileges, keeps the logs and the result on this machine, and prints one envelope.
- `runner.mjs`: what Node runs. It loads the script (a body or a module) and writes its result or its error.
- `rack.mjs`: the `rack` a script holds, the typed rack API; every call goes through its one `call`, held
  to a closed table of routes. `rack.d.ts` is its types, and what `tldrack run --api` prints.
- `lead_relay.py`: for a LEAD's run, the socket its LEAD reads and tells go through, so the lead's key stays
  in the CLI and never reaches the script.
- `script_runs.py`: the bridge's half. One access decision (`RunnerAccess`), and a ring of recent
  runs holding metadata only: who ran, how long, which outcome, how many bytes. Never a value, a
  log line or a path.

What both halves need to agree on lives here: the Node a run needs.
"""

from __future__ import annotations

import re
import subprocess

#: The oldest Node major the runner supports: ES modules with top-level await and `import()` of a
#: file URL, on a line still maintained. `doctor` and `tldrack run` both hold to it.
MIN_NODE_MAJOR = 20
NODE_VERSION_TIMEOUT_SECONDS = 5
_VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)")


def node_major(version: str | None) -> int | None:
    """`v26.13.1` → 26; None for anything that is not a Node version line."""
    found = _VERSION.match((version or "").strip())
    return int(found.group(1)) if found else None


def node_version(node: str | None) -> str | None:
    """What `node --version` prints, or None when there is no `node` or it does not answer."""
    if not node:
        return None
    try:
        done = subprocess.run(
            [node, "--version"], capture_output=True, text=True, timeout=NODE_VERSION_TIMEOUT_SECONDS, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    line = done.stdout.strip()
    return line if done.returncode == 0 and node_major(line) is not None else None


def node_supported(version: str | None) -> bool:
    major = node_major(version)
    return major is not None and major >= MIN_NODE_MAJOR
