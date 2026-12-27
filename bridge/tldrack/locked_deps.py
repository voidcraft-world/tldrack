"""Are the packages this process imports the ones `bridge/uv.lock` pins, and the command that makes it so.

tldrack runs from its checkout, so a pull changes the lock and changes nothing that is installed. The question is asked of
what IS installed, in the environment that asks (`importlib.metadata`), never of what a pull did or of a note left behind:
an install that failed last time, one made by hand and one made by another tool all read right.

NEWER IS NOT BEHIND. `uv tool install --editable` (README § Quickstart) resolves the ranges in `pyproject.toml`, not the
lock, so a fresh install may hold a later release than the lock does. That alone asks for nothing. A package that is missing
or older does (`Drift.behind`). update.py owns when each is acted on.

TWO ENVIRONMENTS, TWO COMMANDS (`sync_commands`). `uv sync` writes `bridge/.venv` and no other place, so for a bridge that
runs from anywhere else (the Quickstart's tool environment) it would report success and leave the bridge as it was. There
the lock is exported and installed into the interpreter that is running, by hash.

The lock is read by its layout and not by a TOML parser: Python 3.10 has none, and uv writes the file. A lock this cannot
read has no pins, so nothing is asked of it: `uv` itself is what refuses a broken one.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

PROJECT = "tldrack"
_NAME = re.compile(r'^name = "([^"]+)"$', re.MULTILINE)
_VERSION = re.compile(r'^version = "([^"]+)"$', re.MULTILINE)
#: A package's runtime dependencies. Its extras and dev groups are tables of their own, below this one.
_DEPENDENCIES = re.compile(r"^dependencies = \[\n(.*?)^\]$", re.MULTILINE | re.DOTALL)
_DEPENDENCY = re.compile(r'^\s*\{ name = "([^"]+)"(.*)\},?$', re.MULTILINE)


@dataclass(frozen=True)
class Drift:
    """One package that is not what the lock pins. `installed` is None when it is missing."""

    name: str
    installed: str | None
    locked: str

    @property
    def behind(self) -> bool:
        """Missing or older. A version neither side can be ordered by counts: different is all that is known."""
        if self.installed is None:
            return True
        mine, pinned = _release(self.installed), _release(self.locked)
        return mine is None or pinned is None or mine < pinned

    def __str__(self) -> str:
        return f"{self.name} {self.installed or 'is not installed'} (the lock has {self.locked})"


def _release(version: str) -> tuple[int, ...] | None:
    """`8.5.1` as numbers; None for anything with more to it than that (a pre-release, a local build)."""
    return tuple(int(part) for part in version.split(".")) if re.fullmatch(r"\d+(\.\d+)*", version) else None


def pinned(lock_text: str) -> dict[str, tuple[set[str], bool]]:
    """What the bridge needs at run time: name → its pinned versions (one, or one per Python version), and whether every
    machine needs it. A dependency under a marker is one some machines do not install."""
    versions: dict[str, set[str]] = {}
    needs: dict[str, list[tuple[str, bool]]] = {}
    for block in lock_text.split("[[package]]\n")[1:]:
        name, version = _NAME.search(block), _VERSION.search(block)
        if name is None or version is None:
            continue
        versions.setdefault(name[1], set()).add(version[1])
        listed = _DEPENDENCIES.search(block.split("\n[", 1)[0] + "\n")
        for dependency in _DEPENDENCY.finditer(listed[1]) if listed else ():
            needs.setdefault(name[1], []).append((dependency[1], "marker = " not in dependency[2]))
    found: dict[str, tuple[set[str], bool]] = {}
    waiting = [(PROJECT, True)]
    while waiting:
        parent, always = waiting.pop()
        for child, everywhere in needs.get(parent, []):
            required = always and everywhere
            if child in versions and (child not in found or (required and not found[child][1])):
                found[child] = (versions[child], required)
                waiting.append((child, required))
    return found


def installed_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def drift(root: Path, installed: Callable[[str], str | None] = installed_version) -> list[Drift]:
    """Every run-time package of the checkout at `root` that this environment does not hold as pinned."""
    try:
        lock_text = (root / "bridge" / "uv.lock").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    found = []
    for name, (versions, required) in sorted(pinned(lock_text).items()):
        have = installed(name)
        if have not in versions and (have is not None or required):
            found.append(Drift(name, have, max(versions, key=lambda version: _release(version) or ())))
    return found


def runs_project_venv(root: Path) -> bool:
    """Whether this process runs `bridge/.venv`, the one `uv sync --project bridge` writes."""
    return Path(sys.prefix).resolve() == (root / "bridge" / ".venv").resolve()


def sync_commands(uv: str, root: Path, *, project_venv: bool, exported: Path) -> list[list[str]]:
    """The commands that install what the lock pins where this process will find it (module docstring). `exported` is a
    file the second pair writes and reads."""
    project = ["--locked", "--project", str(root / "bridge")]
    if project_venv:
        return [[uv, "sync", *project]]
    export = [uv, "export", *project, "--quiet", "--no-default-groups", "--no-emit-project", "--output-file", str(exported)]
    install = [uv, "pip", "install", "--python", sys.executable, "--require-hashes", "--requirements", str(exported)]
    return [export, install]
