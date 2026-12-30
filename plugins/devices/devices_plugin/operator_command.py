"""One run of a command the operator named in settings.json, and the readers for what it prints.

The `test_gate` and `cloud` readouts ask a tool this plugin did not write, so both are held to the same rules:
the command is an argument list and never a shell line, it has a timeout, and its output is untrusted JSON that
is rebuilt field by field. A command that fails is an answer, `{"error": why}`, never an exception.
"""

from __future__ import annotations

import math
import subprocess
from collections.abc import Callable
from pathlib import Path

from voidcraft_world_bridge.shape import typed

#: The longest failure a readout relays: the last stderr line of the command.
ERROR_MAX = 240
#: A text field is clipped here: a label, not a paragraph.
LABEL_MAX = 120

Argv = tuple[str, ...]
Run = Callable[[Argv], "subprocess.CompletedProcess[str]"]


def run_command(argv: Argv, timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 — the operator's own command, a list, never a shell line
        argv,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        start_new_session=True,
    )


def failure(argv: Argv, code: int, stderr: str) -> str:
    """Why `argv` failed: its last stderr line, or its exit code when it said nothing."""
    said = [line.strip() for line in stderr.splitlines() if line.strip()]
    return (said[-1] if said else f"{Path(argv[0]).name} exited ({code})")[:ERROR_MAX]


def ask(argv: Argv, parse: Callable[[str], dict | None], what: str, timeout: float, run: Run | None = None) -> dict:
    """One run of `argv`: what `parse` makes of its output, or `{"error": why}`. `what` names the readout."""
    name = Path(argv[0]).name
    try:
        done = run(argv) if run is not None else run_command(argv, timeout)
    except subprocess.TimeoutExpired:
        return {"error": f"{name} gave no answer in {timeout:g} s"}
    except (OSError, ValueError) as error:  # ValueError: output that is not text
        return {"error": f"{name}: {getattr(error, 'strerror', None) or error}"[:ERROR_MAX]}
    if done.returncode != 0:
        return {"error": failure(argv, done.returncode, done.stderr)}
    return parse(done.stdout) or {"error": f"{name} printed no {what}"}


def amount(value: object) -> float | int | None:
    """A finite, non-negative number, or None (a bool is not a number here)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return value if math.isfinite(value) and value >= 0 else None
    except OverflowError:  # an integer no float holds
        return None


def text_label(value: object, limit: int = LABEL_MAX) -> str | None:
    text = typed(value, str, "").strip()
    return text[:limit] if text else None
