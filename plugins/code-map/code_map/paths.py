"""Which file `/file` may read: the security boundary of this plugin.

A path must be in the last scan's tracked set, so git's own list is the allow-list: a key file or
anything untracked is refused by name before the disk is asked at all. Then, in this order:

1. TEXT KIND: assets and data are sized on the page, never served.
2. CONTAINMENT: it resolves inside the repository. `resolve()` comes first, so a link is judged on
   where it lands.
3. SIZE: lines and columns are capped per request.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

from code_map.classify import classify, is_text_kind

#: Lines per request; the reader asks for the next window as it scrolls.
MAX_LINES = 4000
#: Columns per line: one 40 KB minified line must not become the payload.
MAX_COLS = 400
#: Bytes read before any line is split. Above it the tail is never served (`truncated`).
MAX_READ_BYTES = 4 * 1024 * 1024


class PathRefused(ValueError):
    """Refused path. Never echoes an absolute path back to the client."""


@dataclass(frozen=True)
class ResolvedFile:
    absolute: Path
    relative: str
    lang: str


def resolve_tracked(root: Path, raw: str, tracked: frozenset[str]) -> ResolvedFile:
    if not raw or not raw.strip():
        _refuse("no path given")
    if "\x00" in raw:
        _refuse("path contains a null byte")
    candidate = raw.strip()
    if candidate.startswith(("/", "\\")) or Path(candidate).is_absolute():
        _refuse("path must be repo-relative")
    if candidate not in tracked:
        _refuse("not a tracked file")
    kind, lang = classify(candidate)
    if not is_text_kind(kind):
        _refuse(f"not a text file ({kind})")

    root_real = root.resolve()
    absolute = (root_real / candidate).resolve()
    if not absolute.is_relative_to(root_real):
        _refuse("path escapes the repo root")
    if not absolute.is_file():
        _refuse("no such file")
    return ResolvedFile(absolute=absolute, relative=candidate, lang=lang)


def read_lines_capped(path: Path, start: int = 0, count: int = 400, max_cols: int = MAX_COLS) -> tuple[list[str], int, int, bool]:
    """`(lines, start, total_lines, truncated)` for the window `[start, start + count)`.

    A window past the end is empty, not an error. `truncated`: the file is longer than MAX_READ_BYTES,
    so `total_lines` is a floor."""
    with path.open("rb") as handle:
        data = handle.read(MAX_READ_BYTES + 1)
    truncated = len(data) > MAX_READ_BYTES
    if truncated:
        data = data[:MAX_READ_BYTES]
    text = data.decode("utf-8", errors="replace")
    raw_lines = text.split("\n")
    if raw_lines and raw_lines[-1] == "":
        raw_lines.pop()
    total = len(raw_lines)
    start = max(0, min(start, total))
    count = max(0, min(count, MAX_LINES))
    lines = [line.replace("\t", "    ").rstrip("\r")[:max_cols] for line in raw_lines[start : start + count]]
    return lines, start, total, truncated


def _refuse(reason: str) -> NoReturn:
    raise PathRefused(reason)
