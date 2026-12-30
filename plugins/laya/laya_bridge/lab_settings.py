"""THE owner of `<laya store>/lab-settings.json`: what the operator switched on in the lab, one key per switch.

Stdlib only: owned by plugins/laya/README.md — see "Pure modules".

    {"decision_shadow": "main", "kev_live": true, "kev_live_since": "2026-12-30T17:00:00.000000Z"}

`decision_shadow` is laya-lab's (`decision_shadow.py` § THE SETTING). `kev_live` and `opus_votes`, each with its `_since`, are
the bridge's two switches (`votes.py` § THE SWITCHES). So two programs write one file, each its own key: a write reads the file again under a lock and keeps every other key, and
a file that does not read is never written over, since that would lose them. Reading takes no lock: a write is one rename.
"""

from __future__ import annotations

import fcntl
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from laya_bridge import files
from laya_bridge.paths import lab_settings_path

CAP_BYTES = 1024 * 1024


def read(base: Path) -> dict[str, Any]:
    """Every key, `{}` with no file. OSError, ValueError, RecursionError or `files.SourceError` for one that does not read."""
    raw = files.read_capped(lab_settings_path(base), CAP_BYTES)
    found = files.loads(raw) if raw is not None else {}
    if not isinstance(found, dict):
        raise ValueError("it is not an object")
    return found


def write(base: Path, key: str, value: object) -> None:
    """Set one key and keep the rest. Raises what `read` raises, and writes nothing then."""
    change(base, lambda held: held | {key: value})


def change(base: Path, edit: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """Replace every key by `edit` of what the file holds now, for keys that belong together. Returns what it holds after.
    Raises what `read` raises, and writes nothing then."""
    path = lab_settings_path(base)
    fd = files.open_regular(path.with_name(f".{path.stem}.lock"), os.O_RDWR | os.O_CREAT)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)  # held for one read and one rename; closing the file lets go
        wanted = edit(read(base))
        files.replace_whole(path, (json.dumps(wanted, indent=2, allow_nan=False) + "\n").encode("utf-8"))
        return wanted
    finally:
        os.close(fd)
