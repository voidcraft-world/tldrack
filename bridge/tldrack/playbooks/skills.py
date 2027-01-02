"""The skills a Claude session started in a saved directory would have: what a step can be offered, and what RUN misses.

Read from disk for each reply and kept nowhere. `skills_of` never raises: what cannot be read is left out, because a RUN has
started by the time it is asked.

WHERE. `<directory>/.claude/skills/*/SKILL.md`, then for each Claude account that can launch its own `skills/`, what claude.ai
synced to it, and the plugins installed for it. The directory's own comes first and stands for its name.

LINKS. Every file is judged by its real path. A directory's skill must be inside that directory, so a repository cannot name
a file of the operator's elsewhere. An account's must be inside some Claude account's skills or plugins (accounts link to each
other's) or inside a saved directory (`plugins/claude-skills/scripts/link-skills` links a checkout's skills into an account).
Which directories are saved is the caller's to ask (`routes.py`).

NAMES. A skill answers to its frontmatter `name` and to its folder's. The first is offered, and a step may use either
(https://code.claude.com/docs/en/skills, § How a skill gets its command name).

NOT SEEN: the CLI's built-in skills, which are no files, `.claude/commands`, and the skills of a parent directory. A step that
names one of those works, and RUN still says that it was not found: a warning, never a refusal.

Ported from the `claude-skills` plugin, the part that is needed: `frontmatter.py` (discovery keys only) and `scan.py` (the
places). The plugin scans one project and may not be mounted, and a plugin and the bridge never import each other.
"""

from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple, TypedDict

from voidcraft_world_bridge.shape import typed

from tldrack.playbooks.wire import PLAYBOOK_SKILL_RE, PLAYBOOK_SKILLS_SHOWN, any_line

SKILL_FILE = "SKILL.md"
#: Claude Code's prefix for the skills claude.ai synced to an account, under `skills/synced/<bucket>/`.
SYNCED, SYNCED_PREFIX = "synced", "anthropic-skills"
#: A header is far shorter. What is past it is not read.
HEAD_BYTES = 64 * 1024
JSON_BYTES = 4 * 1024 * 1024
#: Folders looked at in one place.
FOLDERS_MAX = 2000


class SkillRow(TypedDict("_From", {"from": str})):
    name: str
    about: str | None
    partial: bool


class Skills(NamedTuple):
    """`rows` are what is offered, at most PLAYBOOK_SKILLS_SHOWN. `names` is every name that works, also a folder's."""

    rows: list[SkillRow]
    names: frozenset[str]


@dataclass(frozen=True)
class Accounts:
    """Config directories. `launch`: those a session can start on now. `known`: every Claude account's, for their links.
    Made for one reply, whose saved directories are the same throughout: `read` keeps each place that was read for it, so a
    RUN over many directories reads the accounts once, and a folder that accounts share is read once."""

    launch: Sequence[str] = ()
    known: Sequence[str] = ()
    read: dict[tuple[str, str | None], list[_Skill]] = field(default_factory=dict, compare=False)


@dataclass
class _Found:
    about: str | None
    source: str
    accounts: set[str] = field(default_factory=set)


class _Skill(NamedTuple):
    name: str
    folder: str
    about: str | None


def skills_of(directory: str, accounts: Accounts, saved: Iterable[str] = ()) -> Skills:
    """The skills in `directory`, a saved one, and in the accounts that can launch. `saved`: all the saved directories."""
    home = os.path.realpath(directory)
    known = dict.fromkeys(os.path.realpath(root) for root in (*accounts.launch, *accounts.known))
    within = [os.path.realpath(os.path.join(root, part)) for root in known for part in ("skills", "plugins")]
    within += [os.path.realpath(path) for path in saved]
    launch = list(dict.fromkeys(os.path.realpath(root) for root in accounts.launch))

    found: dict[str, _Found] = {}
    names: set[str] = set()
    for skill in _in_folder(Path(home, ".claude", "skills"), [home]):
        found.setdefault(skill.name, _Found(skill.about, "directory"))
        names |= {skill.name, skill.folder}
    for root in launch:
        for skill in _of_account(Path(root), home, within, accounts.read):
            found.setdefault(skill.name, _Found(skill.about, "account")).accounts.add(root)
            names |= {skill.name, skill.folder}
    rows = [
        SkillRow(
            {
                "name": name,
                "about": one.about,
                "from": one.source,
                "partial": one.source == "account" and len(one.accounts) < len(launch),
            }
        )
        for name, one in found.items()
    ]
    rows.sort(key=lambda row: (row["from"] != "directory", row["name"].lower(), row["name"]))
    return Skills(rows[:PLAYBOOK_SKILLS_SHOWN], frozenset(names))


# ── The places ────────────────────────────────────────────────────────────────────────────────────────────────────


def _of_account(
    root: Path, home: str, within: Sequence[str], read: dict[tuple[str, str | None], list[_Skill]]
) -> Iterator[_Skill]:
    places: list[tuple[Path, str | None]] = [(root / "skills", None)]
    places += [(bucket, SYNCED_PREFIX) for bucket in _folders(root / "skills" / SYNCED)]
    places += [(path / "skills", plugin) for plugin, path in _plugins(root, home).items()]
    for place, prefix in places:
        at = (_real(place) or str(place), prefix)
        if at not in read:
            read[at] = list(_in_folder(place, within, prefix))
        yield from read[at]


def _plugins(root: Path, home: str) -> dict[str, Path]:
    """The plugins a session in `home` has on this account: installed for the account or for this directory, and not
    switched off. The last record of a plugin wins, as Claude Code appends them."""
    enabled: dict = {}
    own = [_json(Path(home, ".claude", name), [home]) for name in ("settings.json", "settings.local.json")]
    for settings in (_json(root / "settings.json"), *own):
        enabled.update(typed(settings.get("enabledPlugins"), dict, {}))
    paths = {}
    for key, records in typed(_json(root / "plugins" / "installed_plugins.json").get("plugins"), dict, {}).items():
        for record in typed(records, list, []):
            path, project = typed(record, dict, {}).get("installPath"), typed(record, dict, {}).get("projectPath")
            here = project is None or (isinstance(project, str) and _real(project) == home)
            if here and enabled.get(key) is not False and isinstance(path, str) and os.path.isabs(path):
                paths[key.split("@", 1)[0]] = Path(path)
    return paths


def _folders(place: Path) -> list[Path]:
    try:
        with os.scandir(place) as entries:
            names = [entry.name for _, entry in zip(range(FOLDERS_MAX), entries, strict=False)]
    except (OSError, ValueError):
        return []
    return [place / name for name in sorted(names) if not name.startswith(".")]


def _in_folder(place: Path, within: Sequence[str], prefix: str | None = None) -> Iterator[_Skill]:
    """Every `<place>/*/SKILL.md` that is really inside one of `within`, by name. `prefix`: a plugin's, or claude.ai's."""
    for folder in _folders(place):
        if prefix is None and folder.name.lower() == SYNCED:
            continue
        text = _head(folder / SKILL_FILE, within)
        if text is None:
            continue
        said = header(text)
        own, named = _full(folder.name, prefix), _full(said.get("name", ""), prefix)
        name = next((one for one in (named, own) if _usable(one, prefix)), None)
        if name is not None:
            yield _Skill(name, own if _usable(own, prefix) else name, any_line(said.get("description", "")) or None)


def _full(name: str, prefix: str | None) -> str:
    return name if not name or prefix is None or name.startswith(f"{prefix}:") else f"{prefix}:{name}"


def _usable(name: str, prefix: str | None) -> bool:
    """A name a step can hold. Claude Code keeps claude.ai's prefix to itself."""
    reserved = prefix is None and name.split(":", 1)[0] == SYNCED_PREFIX
    return PLAYBOOK_SKILL_RE.fullmatch(name) is not None and not reserved


# ── Files ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def _real(path: str | Path) -> str | None:
    try:
        return os.path.realpath(path)
    except (OSError, ValueError):
        return None


def _head(path: Path, within: Sequence[str] | None, most: int = HEAD_BYTES) -> str | None:
    """The start of a regular file whose real path is inside one of `within`, or None. `within` None: an account's own
    settings, which the operator may keep anywhere."""
    real = _real(path)
    if real is None or (within is not None and not any(Path(real).is_relative_to(root) for root in within)):
        return None
    try:
        # A link put there since, or a pipe that nobody writes to, is not waited for or followed.
        with os.fdopen(os.open(real, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as file:
            return file.read(most).decode("utf-8", "replace") if stat.S_ISREG(os.fstat(file.fileno()).st_mode) else None
    except (OSError, ValueError):
        return None


def _json(path: Path, within: Sequence[str] | None = None) -> dict:
    try:
        return typed(json.loads(_head(path, within, JSON_BYTES) or "{}"), dict, {})
    except (ValueError, RecursionError):
        return {}


# ── The header ────────────────────────────────────────────────────────────────────────────────────────────────────

_KEY = re.compile(r"(name|description|paths|disable-model-invocation|when_to_use):[ \t]*(.*)")
_BLOCK = re.compile(r"[>|][0-9+-]*")


def header(text: str) -> dict[str, str]:
    """Discovery fields of a SKILL.md, on one line, over several, or in a `>` or `|` block, whose lines are joined.
    Nothing when the header is missing or never ends: such a skill still works, under its folder's name."""
    lines = text.removeprefix("\ufeff").strip().splitlines()
    end = next((at for at, line in enumerate(lines) if at and line.strip() in ("---", "...")), None)
    if end is None or lines[0].strip() != "---":
        return {}
    said: dict[str, str] = {}
    key = None
    for line in lines[1:end]:
        if line[:1] in (" ", "\t", ""):
            if key is not None:
                said[key] = f"{said[key]} {line.strip()}".strip()
            continue
        match = _KEY.fullmatch(line.rstrip())
        key = match[1] if match else None
        if match:
            said[match[1]] = "" if _BLOCK.fullmatch(match[2]) else match[2]
    return {name: _unquoted(value) for name, value in said.items()}


def _unquoted(value: str) -> str:
    return value[1:-1] if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'" else value
