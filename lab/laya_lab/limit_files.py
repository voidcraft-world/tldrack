"""STORED FILES THAT HOLD A LIMIT OR KEEP ROWS OUT OF TRAINING, read so that damage never loosens them.

`files.read_jsonl_capped` drops a line that does not read and takes a missing file for an empty one. That is right for a list
that is only shown. Here it would spend a cap twice or train on a row that was held out.

- `whole_rows` refuses a file that is missing, torn or malformed.
- A file cut at the end of a line still reads whole, and a deleted one reads as nothing spent. So the owner of a ledger that
  this code writes keeps A COUNT BESIDE IT (`write_count`) of what it held at least. It is never above the ledger, whatever
  moment a kill comes, and a ledger that holds less than its count is refused.

Who reads through here says what a person checks and how the file is put right. Every such file stands in
`tests/test_limit_files.py`, and a new lenient reader fails there until it says what a lost line costs.
"""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path
from typing import Any

from laya_bridge import files
from laya_lab import data

COUNT_CAP_BYTES = 1024


def whole_rows(path: Path, cap: int) -> list[dict[str, Any]] | None:
    """Every row, or None when there is no file. ValueError says what is wrong with one that does not read whole."""
    try:
        raw = files.read_capped(path, cap)
    except files.SourceError as error:
        raise ValueError(f"cannot be read ({error})") from None
    if raw is None:
        return None
    if raw and not raw.endswith(b"\n"):
        raise ValueError("ends in a line that was not written whole")
    found, bad = files.parse_jsonl(raw)
    if bad:
        raise ValueError("is malformed")
    return found


def read_count(path: Path, names: Collection[str]) -> dict[str, int] | None:
    """The count under each of `names`, or None when there is no file. ValueError for one that does not read."""
    try:
        text = files.read_capped(path, COUNT_CAP_BYTES)
        if text is None:
            return None
        count: dict[str, Any] = files.loads(text)
        held: dict[str, int] = {name: count[name] for name in names}
        if all(files.is_count(value) for value in held.values()):
            return held
    except (files.SourceError, ValueError, KeyError, TypeError):
        pass
    raise ValueError("has a count that cannot be read")


def write_count(path: Path, **held: int) -> None:
    data.atomic_write_text(path, data.jsonl_line(held))
