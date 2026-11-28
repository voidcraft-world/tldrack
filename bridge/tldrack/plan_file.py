"""A plan file on disk: which copy is the plan, the lock every change takes, and the write.

WHICH COPY. A plan's state lives in the MAIN checkout's copy of the file. A worker in a linked
worktree has its own copy of every tracked file, and ten workers ticking ten copies would be ten
plans. So `main_copy` maps a path inside a linked worktree onto the same file in the main checkout,
and every verb reads and writes that one. The page the operator has open shows a tick at once, and a
step's pull request never carries a changed plan to conflict with the others. The ticks reach git
with the next commit of the main checkout.

THE LOCK. Two workers finish at once. A change is read, mutate, write, and it must be one at a time,
so it runs under `flock` on a lock file. The kernel drops the lock when its holder dies, so there is
no stale lock to delete by hand. The lock file lives under the state directory, keyed by the plan's
path, and never beside the plan: a repository does not collect lock files, and the plan file itself
cannot be the lock because every write replaces it with a new file.

THE WRITE. A temp file in the plan's own directory, then `os.replace`: a reader sees the old plan or
the new one, never half of one. Unlike `atomic_store.atomic_write` a failure here is raised: that
helper keeps a bridge serving from memory, but a tick that did not reach the file did not happen.

The format itself: owned by `plan_doc.py` — see the note there.
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TypeVar

from tldrack import checkouts, paths, plan_doc
from tldrack.plan_doc import PlanError

T = TypeVar("T")

LOCK_DIR = "plan-locks"
#: A plan page larger than this is not a plan page: the block alone is capped at `plan_doc.MAX_PLAN_BYTES`.
MAX_PAGE_BYTES = 1024 * 1024


def main_copy(path: Path) -> Path:
    """`path`, or the same file in the main checkout when `path` is inside a linked worktree and the main
    checkout has that file (module note: which copy). A file the main checkout lacks stays where it is."""
    resolved = path.expanduser().resolve()
    tree = checkouts.linked_tree_holding(str(resolved))
    if tree is None:
        return resolved
    try:
        twin = Path(tree.main) / resolved.relative_to(Path(tree.path).resolve())
    except ValueError:
        return resolved
    return twin if twin.is_file() else resolved


def plan_key(path: Path) -> str:
    """A plan's key, here and on the bridge: a hash of its absolute path."""
    return hashlib.sha256(str(path).encode()).hexdigest()[:16]


@contextmanager
def locked(path: Path) -> Iterator[None]:
    """Hold the plan's lock (module note: the lock)."""
    folder = paths.state_dir() / LOCK_DIR
    folder.mkdir(parents=True, exist_ok=True, mode=paths.PRIVATE_MODE)
    with open(folder / f"{plan_key(path)}.lock", "a", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def read_page(path: Path) -> str:
    try:
        if path.stat().st_size > MAX_PAGE_BYTES:
            raise PlanError(f"{path} is over {MAX_PAGE_BYTES // 1024} KiB: not a plan page")
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as err:
        raise PlanError(f"cannot read {path}: {err}") from err


def read_plan(path: Path) -> dict:
    """The plan a file carries, unchecked: `check` needs to read a plan that is wrong."""
    return plan_doc.read_island(read_page(path))


def write_page(path: Path, text: str) -> None:
    """Replace the file whole (module note: the write)."""
    temp_name: str | None = None
    try:
        fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        if path.exists():
            os.chmod(temp_name, path.stat().st_mode & 0o777)
        else:
            os.chmod(temp_name, 0o644)
        os.replace(temp_name, path)
    except OSError as err:
        if temp_name is not None:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
        raise PlanError(f"cannot write {path}: {err}") from err


def change(path: Path, mutate: Callable[[dict], T], *, restamp: Callable[[str, dict], str] | None = None) -> tuple[dict, str, T]:
    """One change to a plan, under its lock: read, check, `mutate`, check again, write.

    Returns the plan as written, the page as written and what `mutate` returned. A plan that is not
    valid before the change is refused (`tldrack plan check` says why), and so is a change that would
    leave it invalid: this never writes a plan the checker would refuse. `restamp` also rewrites the
    page around the block (`plan_page.stamp`), which is how `draw` upgrades an old page."""
    with locked(path):
        html = read_page(path)
        plan = plan_doc.checked(plan_doc.read_island(html))
        result = mutate(plan)
        plan_doc.checked(plan)
        page = plan_doc.write_island(restamp(html, plan) if restamp else html, plan)
        if page != html:
            write_page(path, page)
        return plan, page, result
