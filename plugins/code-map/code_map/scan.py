"""The files git tracks in one repository, each with its size, line count and whether it differs from HEAD.

`git ls-files` decides what belongs to the project, so nothing here needs an ignore list: node_modules,
virtual environments, build output and caches are untracked by construction.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

from code_map.classify import classify, is_text_kind, is_vendored

#: A text file over this is sized but not counted (`lines` null), so one fixture cannot hold up the scan.
MAX_COUNT_BYTES = 4 * 1024 * 1024
GIT_TIMEOUT_S = 20


class ScanError(RuntimeError):
    """The repository could not be read. The message is safe to send to a page."""


def git(root: Path, *args: str) -> str | None:
    """What `git <args>` printed in `root`, or None. `--no-optional-locks`: a read must never hold the
    index lock while an agent commits."""
    try:
        done = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(root), *args],
            capture_output=True,
            text=True,
            errors="surrogateescape",
            timeout=GIT_TIMEOUT_S,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    return done.stdout if done.returncode == 0 else None


def repository_root(directory: Path) -> Path | None:
    """The top of the work tree `directory` is in; None when it is in none."""
    if not directory.is_dir():
        return None
    top = (git(directory, "rev-parse", "--show-toplevel") or "").rstrip("\n")
    return Path(top) if top else None


def list_tracked(root: Path) -> list[str]:
    listed = git(root, "ls-files", "-z")
    if listed is None:
        raise ScanError("git could not list this repository's files")
    # A name that is not UTF-8 has no JSON spelling; a merge conflict lists one path three times.
    return sorted({path for path in listed.split("\0") if path and path.isprintable()})


def modified_paths(root: Path) -> set[str]:
    """Tracked paths that differ from HEAD, staged or not."""
    entries = iter((git(root, "status", "--porcelain", "-z", "--untracked-files=no") or "").split("\0"))
    paths = set()
    for entry in entries:
        if len(entry) < 4:
            continue
        paths.add(entry[3:])
        if "R" in entry[:2] or "C" in entry[:2]:
            next(entries, None)  # a rename is followed by the path it came from
    return paths


def count_lines(path: Path, size: int) -> int | None:
    """Lines, a last one with no newline included. None when the file is over the cap or unreadable."""
    if size > MAX_COUNT_BYTES:
        return None
    try:
        data = path.read_bytes()
    except OSError:
        return None
    return data.count(b"\n") + (0 if not data or data.endswith(b"\n") else 1)


def scan_file(root: Path, rel: str, modified: bool) -> dict | None:
    """One row, or None for a file that is tracked and gone from disk, or that is a link or a submodule:
    a link's target is counted where it lives, or is outside the repository."""
    absolute = root / rel
    try:
        if absolute.is_symlink() or not absolute.is_file():
            return None
        size = absolute.stat().st_size
    except OSError:
        return None
    kind, lang = classify(rel)
    return {
        "path": rel,
        "bytes": size,
        "lines": count_lines(absolute, size) if is_text_kind(kind) else None,
        "kind": kind,
        "lang": lang,
        "vendored": is_vendored(rel),
        "modified": modified,
    }


def scan_repository(root: Path) -> dict:
    started = time.monotonic()
    tracked = list_tracked(root)
    modified = modified_paths(root)
    rows = (scan_file(root, rel, rel in modified) for rel in tracked)
    return {
        "branch": (git(root, "branch", "--show-current") or "").strip() or None,
        "sha": (git(root, "rev-parse", "--short", "HEAD") or "").strip() or None,
        "files": [row for row in rows if row is not None],
        "scan_ms": int((time.monotonic() - started) * 1000),
    }
