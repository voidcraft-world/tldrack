"""Session-owned output snapshots. Native registration is the only writer.

Sources are opened component-by-component below tmux's starting workspace with
O_NOFOLLOW; neither a traversal nor a swapped symlink can escape that boundary.
The shelf stores copies, so a rename, source deletion or bridge restart loses no output.
Raw HTML is never served on the bridge origin: artifact_page.py owns the preview.

── WHICH OLD VERSIONS ARE KEPT ────────────────────────────────────────────
An agent rewrites a file many times between two looks, so "the previous version" is rarely the one
the operator knows. Three pointers on a row name the versions worth keeping beside the current one:

- `seen`: the version the operator last had on screen.
- `base`: the version CHANGES compares with: the one they looked at before this visit, or the one
  they sent comments on.
- `delivered`: the exact file a playbook step delivered, independent of later edits and visits.

The rack page decides the first two (`ui/src/agent-rack/canvas-artifacts.ts` § WHAT CHANGES COMPARES
WITH) and says so through `mark`; this store only holds them. Every other version goes at the next
write, so a file costs at most four copies. An unopened file outside a playbook still keeps one.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
import threading
import time
from pathlib import Path

from agent_canvas.paths import canvas_dir, ensure_canvas_dir, normalize_key

MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_ARTIFACTS = 32
MAX_INDEX_BYTES = 128 * 1024
ARTIFACT_ID = re.compile(r"[a-f0-9]{24}")
REVISION = re.compile(r"[a-f0-9]{64}")
#: A row's optional pointers to older versions (module note).
POINTERS = ("seen", "base")
KEPT = (*POINTERS, "delivered")
#: `ArtifactStore.list` hides the builtin from the annotations below it.
Rows = list[dict]
FILE_TYPES = {
    ".html": "text/html",
    ".htm": "text/html",
    ".md": "text/plain",
    ".txt": "text/plain",
    ".json": "text/plain",
    ".csv": "text/plain",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
}


def read_bounded(path: Path, limit: int) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError("saved artifact must be a regular file")
        data = source.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"artifact exceeds {limit // 1024} KiB")
    return data


def read_source(workspace: Path, raw: str) -> tuple[Path, bytes]:
    root = workspace.resolve(strict=True)
    path = Path(raw)
    if not path.is_absolute():
        path = root / path
    try:
        relative = path.relative_to(root)
    except ValueError:
        raise ValueError("artifact must be inside this session workspace") from None
    if not relative.parts or any(part.startswith(".") for part in relative.parts):
        raise ValueError("hidden paths and traversal are not artifacts")
    if relative.suffix.lower() not in FILE_TYPES:
        raise ValueError("supported artifacts: HTML, Markdown, text, JSON, CSV, PNG, JPEG, WebP, PDF")
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in relative.parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        file_fd = os.open(relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(file_fd, "rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise ValueError("artifact source must be a regular file")
            data = source.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise ValueError("artifact exceeds 8 MiB")
        return relative, data
    finally:
        os.close(fd)


def atomic_write(path: Path, data: bytes) -> None:
    fd, temp = tempfile.mkstemp(prefix=".artifact-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as target:
            target.write(data)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def checked_revision(value: object) -> str:
    """A revision goes into a file name, so it is a sha256 in hex or it is refused."""
    if not isinstance(value, str) or not REVISION.fullmatch(value):
        raise ValueError("invalid artifact revision")
    return value


class ArtifactStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()

    def directory(self, key: str, *, create: bool = False) -> Path:
        if normalize_key(key) != key:
            raise ValueError("invalid artifact session key")
        root = ensure_canvas_dir() if create else canvas_dir()
        for part in ("artifacts", key):
            root = root / part
            if root.is_symlink():
                raise ValueError("artifact directories cannot be symlinks")
            if create:
                root.mkdir(exist_ok=True)
        return root

    def _index(self, key: str) -> list[dict]:
        try:
            rows = json.loads(read_bounded(self.directory(key) / "index.json", MAX_INDEX_BYTES))
        except FileNotFoundError:
            return []
        if not isinstance(rows, list) or len(rows) > MAX_ARTIFACTS:
            raise ValueError("invalid artifact index")
        for row in rows:
            if (
                not isinstance(row, dict)
                or not ARTIFACT_ID.fullmatch(str(row.get("id", "")))
                or not REVISION.fullmatch(str(row.get("revision", "")))
                or row.get("mime") not in FILE_TYPES.values()
                or not isinstance(row.get("name"), str)
                or not isinstance(row.get("path"), str)
                or any(name in row and not REVISION.fullmatch(str(row[name])) for name in KEPT)
            ):
                raise ValueError("invalid artifact entry")
        return rows

    def list(self, key: str) -> list[dict]:
        with self._lock:
            rows = self._index(key)
            result = []
            for row in rows:
                item = dict(row)
                path = self.directory(key) / f"{row['id']}-{row['revision']}.bin"
                if path.is_symlink() or not path.is_file():
                    item["error"] = "Saved artifact is missing; register the file again."
                result.append(item)
            return result

    def register(self, key: str, workspace: Path, raw: str, *, delivery: bool = False) -> dict:
        relative, data = read_source(workspace, raw)
        if len(str(relative)) > 2048:
            raise ValueError("artifact path is too long")
        artifact_id = hashlib.sha256(str(relative).encode()).hexdigest()[:24]
        revision = hashlib.sha256(data).hexdigest()
        row = {
            "id": artifact_id,
            "revision": revision,
            "name": relative.name,
            "path": relative.as_posix(),
            "mime": FILE_TYPES[relative.suffix.lower()],
            "bytes": len(data),
            "updated": int(time.time()),
        }
        with self._lock:
            rows = self._index(key)
            previous = next((r for r in rows if r["id"] == artifact_id), None)
            if delivery and previous and previous.get("delivered", revision) != revision:
                raise ValueError("a different revision was already delivered")
            if previous and previous["revision"] == revision and (not delivery or "delivered" in previous):
                try:
                    if self.read(key, artifact_id)[1] == data:
                        return previous
                except (OSError, ValueError):
                    pass  # Re-registering also repairs a lost or damaged snapshot.
            rows = [r for r in rows if r["id"] != artifact_id]
            if len(rows) >= MAX_ARTIFACTS:
                raise ValueError("artifact shelf is full (32 files)")
            row.update({name: previous[name] for name in KEPT if previous and name in previous})
            if delivery:
                row["delivered"] = revision
            directory = self.directory(key, create=True)
            atomic_write(directory / f"{artifact_id}-{revision}.bin", data)
            rows.insert(0, row)
            self._save(directory, rows, row)
        return row

    def _save(self, directory: Path, rows: Rows, row: dict) -> None:
        """Write the index, then drop every version of `row` it no longer names (module note)."""
        atomic_write(directory / "index.json", json.dumps(rows).encode())
        kept = {f"{row['id']}-{row[name]}.bin" for name in ("revision", *KEPT) if name in row}
        for path in directory.glob(f"{row['id']}-*.bin"):
            if path.name not in kept:
                path.unlink(missing_ok=True)

    def _find(self, key: str, artifact_id: object) -> tuple[Rows, dict]:
        """The shelf's rows and the one asked for."""
        if not isinstance(artifact_id, str) or not ARTIFACT_ID.fullmatch(artifact_id):
            raise ValueError("invalid artifact id")
        rows = self._index(key)
        row = next((r for r in rows if r["id"] == artifact_id), None)
        if row is None:
            raise FileNotFoundError("artifact not registered for this session")
        return rows, row

    def mark(self, key: str, artifact_id: object, seen: object, base: object = None) -> dict:
        """Point `seen` and `base` at versions of this file; `base` None clears it. A page names what its last poll
        listed, and the agent may have replaced that since: a version no longer held is nothing to keep, so it is
        passed over, never an error that would cost the operator the comment it came with."""
        with self._lock:
            rows, row = self._find(key, artifact_id)
            directory = self.directory(key)
            wanted = {"seen": seen} if base is None else {"seen": seen, "base": base}
            for name, revision in list(wanted.items()):
                if not (directory / f"{row['id']}-{checked_revision(revision)}.bin").is_file():
                    del wanted[name]
            if "seen" in wanted and {name: row[name] for name in POINTERS if name in row} != wanted:
                for name in POINTERS:
                    row.pop(name, None)
                row.update(wanted)
                self._save(directory, rows, row)
            return row

    def read(self, key: str, artifact_id: str, revision: str | None = None) -> tuple[dict, bytes]:
        """One version's bytes, with the row's `revision` naming the version answered. A version no longer
        kept is a FileNotFoundError; None asks for the current one."""
        with self._lock:
            _rows, row = self._find(key, artifact_id)
            wanted = checked_revision(row["revision"] if revision is None else revision)
            data = read_bounded(self.directory(key) / f"{artifact_id}-{wanted}.bin", MAX_FILE_BYTES)
            if hashlib.sha256(data).hexdigest() != wanted:
                raise ValueError("saved artifact failed its content check; register it again")
            return {**row, "revision": wanted}, data
