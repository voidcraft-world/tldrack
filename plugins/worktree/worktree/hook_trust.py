"""Whether a repository's bootstrap hook may run: the operator's pin.

── Why a pin ───────────────────────────────────────────────────────────────
The hook is code the REPOSITORY supplies, and it would run on every worktree
create and sync, from the rack's button, from `wt`, and from Claude Code's
`WorktreeCreate` hook. git never runs a hook that a clone brings with it, and
neither does this: a hook runs only when the sha256 of its bytes equals the one
the operator pinned for that repository, after reading it (`wt trust <pin>`, or
the rack's `POST /trust-hook`, which sends the pin it showed). A hook that
changes stops running until it is pinned again; an unpinned one is a note on the
row, never a refused create.

The bytes that were hashed are the bytes that run: `create.run_bootstrap` copies
them to a private temp file first, so a write between the check and the run
changes nothing.

── Two hooks, two modes ────────────────────────────────────────────────────
`.tldrack/bootstrap.sh` is the legacy hook: it always runs with `/bin/bash`,
whatever its `#!` line or mode bits say. `.tldrack/bootstrap` (no extension)
runs as its own program, so its `#!` line picks the interpreter, and it must be
executable in the checkout. When both exist the `.sh` wins (`repo.py`), so a
repository that adds the new file changes nothing until it removes the old one.

The same bytes mean different programs in the two modes (a Bash body behind a
`#!/usr/bin/env node` line), so a pin binds the MODE as well as the digest. A
legacy pin is the bare digest, as it always was, and is read as it stands; an
executable pin is `exec:<digest>`. Renaming identical bytes from one file to
the other leaves them unpinned until the operator reads them again, and the pin
the operator types must name the mode they were shown.

The pins are one file in the state directory, keyed by the main checkout's
resolved path, shared by every door. An older reader drops an `exec:` pin it
does not know, which leaves that hook unpinned: it fails closed.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path

from worktree.row_store import load_store_file, persist_atomically
from worktree.store import resolve_store_path

TRUST_FILE_NAME = "worktree-trusted-hooks.json"
TRUST_FILE_VERSION = 1
#: A bootstrap hook is a short script; past this it is not read, so not run.
HOOK_MAX_BYTES = 256 * 1024
#: Pins kept; past this the file is a mistake, and the oldest go.
PINS_MAX = 256

HEX = frozenset("0123456789abcdef")

#: The directory a repository keeps its hooks in, and the two bootstrap files.
HOOK_DIR = ".tldrack"
LEGACY_HOOK = "bootstrap.sh"
EXEC_HOOK = "bootstrap"

#: How a hook runs. Bash: `/bin/bash <copy> …`. Exec: `<copy> …`, by its `#!`.
MODE_BASH = "bash"
MODE_EXEC = "exec"
_MODE_WORDS = {MODE_BASH: "run with /bin/bash", MODE_EXEC: "run as its own program, by its #! line"}
EXEC_PIN_PREFIX = f"{MODE_EXEC}:"


def trust_path() -> Path:
    """Beside the unkeyed PR store, so a test that relocates that relocates this."""
    return resolve_store_path().parent / TRUST_FILE_NAME


def digest_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_digest(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and set(value) <= HEX


def mode_of(script: Path) -> str:
    """The extensionless entry runs as a program; anything else is the legacy
    Bash hook, so a path this module does not know runs the way it always did."""
    return MODE_EXEC if Path(script).name == EXEC_HOOK else MODE_BASH


def label_of(script: Path) -> str:
    """How every note and readout names the hook: `.tldrack/<file>`."""
    return f"{HOOK_DIR}/{Path(script).name}"


def describe_mode(mode: str) -> str:
    return _MODE_WORDS[mode]


def pin_of(mode: str, digest: str) -> str:
    """What the operator pins: the bare digest for Bash, as it always was, else
    `exec:<digest>`, so one approval can never be read in the other mode."""
    return digest if mode == MODE_BASH else EXEC_PIN_PREFIX + digest


def parse_pin(value: object) -> tuple[str, str] | None:
    """`pin_of`'s inverse: `(mode, digest)`, or None for anything else."""
    if not isinstance(value, str):
        return None
    mode, digest = (MODE_EXEC, value[len(EXEC_PIN_PREFIX) :]) if value.startswith(EXEC_PIN_PREFIX) else (MODE_BASH, value)
    return (mode, digest) if is_digest(digest) else None


def read_hook_file(script: Path) -> tuple[bytes, bool] | None:
    """`(bytes, executable)` from ONE open of the hook, or None when it is gone,
    unreadable, not a regular file or too big to be one. The mode bits and the
    bytes come from the same file, so a swap between two looks cannot pair one
    file's bytes with another's executable bit. Opened non-blocking so a FIFO in
    its place cannot hang a request thread."""
    try:
        fd = os.open(script, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > HOOK_MAX_BYTES:
            return None
        with os.fdopen(fd, "rb", closefd=False) as handle:
            data = handle.read(HOOK_MAX_BYTES + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(data) > HOOK_MAX_BYTES:
        return None
    return data, bool(info.st_mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH))


def read_hook(script: Path) -> bytes | None:
    """The hook's bytes, or None when it is gone, unreadable or too big to be one."""
    found = read_hook_file(script)
    return found[0] if found is not None else None


#: Bidirectional controls: they reorder what a terminal draws, so a review could
#: read a line other than the one that runs.
_BIDI = frozenset(chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A), 0x200E, 0x200F, 0x061C))


def printable(data: bytes) -> tuple[str, int]:
    """The hook as text a person can review, and how many characters had to be shown
    escaped. Every control character but newline and tab (ESC, CR, backspace, C1)
    and every bidi control becomes a visible `\\xNN` / `\\uNNNN`: a hook must not
    be able to draw something other than what it is on the reviewer's terminal."""
    out: list[str] = []
    escaped = 0
    for char in data.decode("utf-8", "backslashreplace"):
        code = ord(char)
        if char in "\n\t" or (code >= 0x20 and code != 0x7F and not 0x80 <= code <= 0x9F and char not in _BIDI):
            out.append(char)
            continue
        escaped += 1
        out.append(f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}")
    return "".join(out), escaped


def _key(main_checkout: Path) -> str:
    return str(Path(main_checkout).expanduser().resolve())


def _parse(text: str) -> dict[str, str]:
    data = json.loads(text)
    if not isinstance(data, dict) or data.get("version") != TRUST_FILE_VERSION:
        raise ValueError("not a hook trust file")
    pins = data.get("pins")
    return {k: v for k, v in pins.items() if isinstance(k, str) and parse_pin(v)} if isinstance(pins, dict) else {}


def pins() -> dict[str, str]:
    return load_store_file(trust_path(), _parse, {})


def pinned(main_checkout: Path) -> str | None:
    """The repository's pin as stored: a bare digest (Bash) or `exec:<digest>`."""
    return pins().get(_key(main_checkout))


def status(main_checkout: Path, script: Path | None) -> dict:
    """The selected hook for the `/repos` row and `wt trust`: its file, how it
    runs, its sha256, the pin that trusts it, whether that pin is the one held,
    and whether the file is executable. Every value None-ish when there is no
    hook, or none that can be read."""
    found = read_hook_file(script) if script is not None else None
    if script is None or found is None:
        return {
            "sha256": None,
            "trusted": False,
            "hook": label_of(script) if script is not None else None,
            "mode": mode_of(script) if script is not None else None,
            "pin": None,
            "executable": None,
        }
    data, executable = found
    digest = digest_of(data)
    mode = mode_of(script)
    want = pin_of(mode, digest)
    return {
        "sha256": digest,
        "trusted": pinned(main_checkout) == want,
        "hook": label_of(script),
        "mode": mode,
        "pin": want,
        "executable": executable,
    }


def pin(main_checkout: Path, script: Path | None, sha256: object) -> str | None:
    """Trust the hook whose bytes hash to the digest in `sha256` → None, or why
    not. `sha256` is the PIN the operator was shown (`pin_of`): its mode must be
    the selected hook's, and its digest the hook's bytes now."""
    parsed = parse_pin(sha256)
    if parsed is None:
        return "sha256 is 64 lowercase hex characters"
    data = read_hook(script) if script is not None else None
    if script is None or data is None:
        return "this repository has no bootstrap hook"
    mode = mode_of(script)
    current = pin_of(mode, digest_of(data))
    if parsed[0] != mode:
        return (
            f"that pin is for a hook that will {describe_mode(parsed[0])}; "
            f"this repository's is {label_of(script)}, which will {describe_mode(mode)}: read it, then pin {current}"
        )
    if parsed[1] != digest_of(data):
        return f"the hook changed since it was shown: its pin is now {current}"
    table = pins()
    table.pop(_key(main_checkout), None)
    table[_key(main_checkout)] = current
    kept = dict(list(table.items())[-PINS_MAX:])
    persist_atomically(
        trust_path(),
        json.dumps({"version": TRUST_FILE_VERSION, "pins": kept}, indent=1),
        kept="the pin, until the bridge restarts",
    )
    return None


def verified_hook(main_checkout: Path, script: Path) -> tuple[bytes | None, str | None]:
    """`(bytes to run, None)`, or `(None, the note that says why it did not run)`.
    The note names the selected hook and the exact pin that would trust it."""
    found = read_hook_file(script)
    if found is None:
        return None, "bootstrap hook missing or unreadable"
    data, executable = found
    mode = mode_of(script)
    want = pin_of(mode, digest_of(data))
    trusted = pinned(main_checkout)
    if trusted == want:
        if mode == MODE_EXEC and not executable:
            return None, f"bootstrap hook not run: {label_of(script)} is not executable (chmod +x it)"
        return data, None
    held = parse_pin(trusted)
    if held is None:
        why = "not trusted yet"
    elif held[1] == digest_of(data):
        why = f"trusted only to {describe_mode(held[0])}"
    else:
        why = "changed since it was trusted"
    return None, f"bootstrap hook not run: {label_of(script)} is {why}. Read it, then: wt trust {want}"
