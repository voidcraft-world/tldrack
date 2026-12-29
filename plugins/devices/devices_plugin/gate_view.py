"""The test gate readout for this machine's row: how many test files ran, and how many did not need to.

A test gate is the operator's own: a tool that agents ask for tests, which reuses a pass, waits for a run in
progress, runs the file or leaves it for a later full run. This plugin has none of its own. The operator names a
command in the `test_gate` setting (README § Settings) and switches TEST GATE on, on the Settings page.

The command runs only when a GET finds the last answer older than `EVERY_SECONDS`, on a thread of its own, so a
GET never waits for it and a closed section starts nothing.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

#: The bridge's switch (`bridge/tldrack/features.py` `TEST_GATE`).
FEATURE = "test_gate"
EVERY_SECONDS = 30.0
TIMEOUT_SECONDS = 20.0
ERROR_MAX = 240
#: The counts a readout carries. What each one means: README § Settings, `test_gate`.
COUNTS = ("days", "runs", "files", "ran", "reused", "joined", "left", "saved_s", "jobs", "waited", "waited_s")

Run = Callable[[tuple[str, ...]], "subprocess.CompletedProcess[str]"]


def run_command(argv: tuple[str, ...]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 — the operator's own command, a list, never a shell line
        argv,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=TIMEOUT_SECONDS,
        check=False,
        start_new_session=True,
    )


def _count(value: object) -> float | int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if 0 <= value < 1e12 else None


def parse_gate(text: str) -> dict | None:
    """The last line of the command's output as a readout, rebuilt from the documented fields only; None
    when it is not one. A count it does not give is None."""
    lines = text.strip().splitlines()
    try:
        raw = json.loads(lines[-1]) if lines else None
    except ValueError:
        return None
    if not isinstance(raw, dict) or _count(raw.get("files")) is None:
        return None
    off = raw.get("reuse_off")
    return {
        **{key: _count(raw.get(key)) for key in COUNTS},
        "reuse_off": off[:ERROR_MAX] if isinstance(off, str) and off else None,
        "error": None,
    }


def read_gate(argv: tuple[str, ...], run: Run = run_command) -> dict:
    """One run of the command: its readout, or `{"error": why}`."""
    name = Path(argv[0]).name
    try:
        done = run(argv)
    except subprocess.TimeoutExpired:
        return {"error": f"{name} gave no answer in {TIMEOUT_SECONDS:g} s"}
    except OSError as error:
        return {"error": f"{name}: {error.strerror or error}"[:ERROR_MAX]}
    if done.returncode != 0:
        said = done.stderr.strip().splitlines()
        return {"error": (said[-1] if said else f"{name} exited ({done.returncode})")[:ERROR_MAX]}
    return parse_gate(done.stdout) or {"error": f"{name} printed no test gate readout"}


class GateReader:
    """The last readout, refreshed behind the reader's back."""

    def __init__(
        self, argv: tuple[str, ...], *, read: Callable[[tuple[str, ...]], dict] = read_gate, clock=time.monotonic
    ) -> None:
        self._argv = argv
        self._read = read
        self._clock = clock
        self._lock = threading.Lock()
        self._last: dict | None = None
        self._asked_at: float | None = None
        self._busy = False

    def latest(self) -> dict | None:
        """The last answer, None before the first. Starts a fresh read when it is old; never waits."""
        with self._lock:
            now = self._clock()
            if not self._busy and (self._asked_at is None or now - self._asked_at >= EVERY_SECONDS):
                self._busy, self._asked_at = True, now
                threading.Thread(target=self._refresh, name="devices-test-gate", daemon=True).start()
            return self._last

    def _refresh(self) -> None:
        answer: dict = {"error": "the test gate command could not be read"}
        try:
            answer = self._read(self._argv)
        finally:
            with self._lock:
                self._last, self._busy = answer, False
