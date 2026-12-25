"""The raw archive: a lossless, compressed copy of every conversation file, kept after the source
is reaped. Why: `ledger/__init__.py` (Claude deletes its transcripts after 30 days).

── APPEND-ONLY FRAMES ──────────────────────────────────────────────────────────
A transcript only ever grows, so its archive does too: each ingest compresses the bytes past
`archived_bytes`, up to the last newline (a half-written line waits for the next run), and APPENDS
them as one more compressed frame. zstd and gzip both decode concatenated frames as one stream
(`read_archive`), so a 200 MB conversation is compressed once, in pieces, never again whole.

A file that SHRANK, or whose first 4 KiB changed, was rewritten; its archive so far is kept as a
numbered generation (`<name>.g1.zst`) and a new one starts. Nothing in the archive is ever deleted,
and no generation is ever written over: a rotation takes the next free name (`rotate_generation`).
The one cut is `cut_back`'s, of frames past a length the index committed.

Sidecars (`*.meta.json`, workflow journals, `tool-results/*`) are small and rewritten in place by
their writer, so each change replaces their archive copy whole, atomically.

Codec: zstd from the 3.14 stdlib (`compression.zstd`) where present, else gzip. The extension says
which, and `read_archive` follows the extension, so a ledger moved between interpreters still reads.
"""

from __future__ import annotations

import gzip
import hashlib
import os
from pathlib import Path

try:
    from compression import zstd as _zstd
except ImportError:  # pragma: no cover — interpreters before 3.14
    _zstd = None

CODEC = "zst" if _zstd is not None else "gz"
ZSTD_LEVEL = 9
GZIP_LEVEL = 6
HEAD_BYTES = 4096
#: The source is read this much at a time and each read becomes a frame, so a first backfill never holds a
#: whole 200 MB file in memory twice. A read ends anywhere, so the line it cuts is carried into the next
#: frame: only a frame that ends such a line is longer than this, by that line's length.
FRAME_MAX = 32 * 1024 * 1024


def _require_zstd():
    if _zstd is None:
        raise RuntimeError("zstd is not available in this interpreter")
    return _zstd


def compress(data: bytes, codec: str = CODEC) -> bytes:
    if codec == "zst":
        return _require_zstd().compress(data, level=ZSTD_LEVEL)
    return gzip.compress(data, compresslevel=GZIP_LEVEL, mtime=0)


def decompress(data: bytes, codec: str) -> bytes:
    if codec == "zst":
        return _require_zstd().decompress(data)
    return gzip.decompress(data)


def codec_of(path: Path) -> str:
    return "zst" if path.suffix == ".zst" else "gz"


def read_archive(path: Path) -> bytes:
    """The archived bytes, every frame joined — byte-identical to the source prefix it covers."""
    return decompress(path.read_bytes(), codec_of(path))


def head_hash(path: Path, size: int | None = None) -> str:
    with path.open("rb") as handle:
        data = handle.read(HEAD_BYTES if size is None else min(HEAD_BYTES, size))
    return hashlib.sha256(data).hexdigest()[:32]


def archive_path_for(raw_root: Path, source: str, profile: str, rel: str) -> Path:
    return raw_root / source / profile / f"{rel}.{CODEC}"


def generation_path(path: Path, generation: int) -> Path:
    suffix = f".{codec_of(path)}"
    return path.with_name(path.name[: -len(suffix)] + f".g{generation}{suffix}")


def _private_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)


def _open_append(path: Path):
    _private_parent(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    return os.fdopen(fd, "ab")


def append_lines(source: Path, dest: Path, start: int, size: int) -> int:
    """Append source[start:size], cut back to the last newline, as frames. Returns bytes consumed.
    Only the end of the source is a half-written line: one cut by the end of a READ is carried into the next."""
    if size <= start:
        return 0
    consumed = 0
    with source.open("rb") as handle, _open_append(dest) as out:
        handle.seek(start)
        remaining = size - start
        carried: list[bytes] = []
        while remaining > 0:
            chunk = handle.read(min(FRAME_MAX, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            cut = chunk.rfind(b"\n")
            if cut < 0:
                carried.append(chunk)
                continue
            whole = b"".join([*carried, chunk[: cut + 1]])
            out.write(compress(whole))
            consumed += len(whole)
            carried = [chunk[cut + 1 :]]
    return consumed


def cut_back(dest: Path, size: int) -> int:
    """Cut the archive back to `size`, the length the ledger last committed for it, and return the bytes cut:
    frames past it were written by a run that died before its commit (ingest.py § THE ARCHIVE'S COMMIT POINT).
    Only to a POSITIVE length: 0 is also what an index that never measured this archive says (a lost or
    restored `ledger.sqlite`), and that archive is kept whole by the caller instead. An archive shorter than
    `size` is left as it is: nothing here repairs what it did not write."""
    if size <= 0:
        return 0
    try:
        actual = dest.stat().st_size
    except FileNotFoundError:
        return 0
    if actual <= size:
        return 0
    os.truncate(dest, size)
    return actual - size


def archive_bytes(dest: Path) -> int:
    """The archive file's size on disk, 0 when there is none."""
    try:
        return dest.stat().st_size
    except FileNotFoundError:
        return 0


def rotate_generation(dest: Path, generation: int) -> int:
    """Keep the archive of a rewritten file as generation `generation`, or the first free number above it, and
    return the number used. Never over a file: the counter lives in the index, which can be lost while the
    generations stay, so a name already taken is skipped. A hard link then an unlink, because a link refuses an
    existing name where a rename would replace it; a crash between the two leaves the archive under both
    names, which the next rotation keeps as one more generation."""
    if not dest.exists():
        return generation
    while True:
        try:
            os.link(dest, generation_path(dest, generation))
        except FileExistsError:
            generation += 1
            continue
        dest.unlink()
        return generation


def replace_whole(source: Path, dest: Path) -> int:
    """Archive a sidecar whole, atomically. Returns its size."""
    data = source.read_bytes()
    _private_parent(dest)
    tmp = dest.with_name(dest.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as out:
        out.write(compress(data))
    tmp.replace(dest)
    return len(data)
