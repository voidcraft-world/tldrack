"""Which plugin directories the bridge mounts, and where that list came from.

ORDER. `TLDRACK_PLUGINS` (colon-separated dirs) wins. Then `<config>/plugins.json`
(`{"version": 1, "plugins": [dirs]}`): a file that EXISTS wins outright, even
`{"plugins": []}` or one the core cannot parse, because writing it is the operator's choice.
Neither present: the checkout's default-on plugins (`DEFAULT_PLUGINS`), so a fresh clone
mounts worktree controls and Laya verdicts without a config file. An installed wheel has no
checkout beside it, so it mounts none, as before.

The env var and the file are read by the core's `discover_plugin_dirs`; this module only adds
the third source and names which one answered (`tldrack doctor`, the startup echo).

EXTRAS: EVERY PLUGIN THE BRIDGE FOUND HAS A ROW. A plugin under the checkout's own `plugins/` that
the source did not name is not mounted, and is still offered: `checkout_extras` finds them, and
each gets a switch that starts off (`features.py` owns the switch and where the answer is stored).
On a fresh clone those are coordinator and devices. Beside a `plugins.json` of the operator's they
are every checkout plugin that file leaves out, so a plugin is switched on for the first time from
the Settings page and the file is not edited by hand. The directory is always one this module found
by walking the checkout's `plugins/`; nothing a page sends names it, and no other directory is
walked: a plugin kept anywhere else mounts only by being named in the list.

AN EXACT LIST TAKES NO EXTRAS (`exact_list`). Three lists are what they say and nothing more, and a
page can then only subtract from them:

- `TLDRACK_PLUGINS` is set: the variable pins one launch;
- `plugins.json` says so itself, with `"exact": true` beside its `"plugins"`;
- `plugins.json` cannot be read as a plugin list (not JSON, not an object, no list of plugins, or
  an `exact` that is not true or false): what the operator meant is unknown, so nothing is added.

The second is what keeps a sealed dev rack sealed: `scripts/dev_rack.py` writes a `plugins.json`
that leaves out the one plugin that binds a port of its own and marks the list exact, so no press
on its Settings page can mount it. The key is this bridge's own; the core reads `"plugins"` alone.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from voidcraft_world_bridge.plugins import ENTRY_MODULE, PLUGIN_NAME_RE, discover_plugin_dirs

# This bridge's own names, so the core's plugin variable never reaches it.
PLUGINS_ENV = "TLDRACK_PLUGINS"
PLUGINS_FILE = "plugins.json"

#: The plugins on by default, in mount order. `plugins/README.md` lists each one's default;
#: coordinator and devices are off. A test holds every name to a `plugins/<name>/` in the tree.
DEFAULT_PLUGINS = ("worktree", "agent-canvas", "claude-skills", "laya", "phone-link", "code-map")

ENV, FILE, DEFAULTS, NONE = "env", "plugins.json", "checkout defaults", "none"


def checkout_plugins_dir() -> Path:
    """`plugins/` of the checkout this package runs from (it may not exist: an installed wheel).
    Found the way `ui_static.checkout_ui_dir` finds `ui/`."""
    return Path(__file__).resolve().parents[2] / "plugins"


def default_plugin_dirs(root: Path | None = None) -> list[Path]:
    """Each default-on plugin whose entry module is in the checkout, in `DEFAULT_PLUGINS` order."""
    root = checkout_plugins_dir() if root is None else root
    return [root / name for name in DEFAULT_PLUGINS if (root / name / ENTRY_MODULE).is_file()]


def resolved(path: Path) -> Path:
    """`path` with its links followed, or as given when the disk will not say."""
    try:
        return path.resolve()
    except (OSError, RuntimeError):
        return path


#: The key of `plugins.json` that marks its list exact (module docstring § An exact list).
EXACT_KEY = "exact"


def exact_list(env: Mapping[str, str], config_path: Path) -> bool:
    """Whether the plugin list takes no extras (module docstring § An exact list takes no extras).
    No variable and no file is the checkout's defaults, which do; so does a `plugins.json` that
    reads as a plugin list and does not say `"exact": true`."""
    if env.get(PLUGINS_ENV):
        return True
    try:
        data = json.loads(config_path.read_text())
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True
    if not isinstance(data, dict) or not isinstance(data.get("plugins"), list):
        return True
    return data.get(EXACT_KEY, False) is not False


def checkout_extras(dirs: list[Path], env: Mapping[str, str], config_path: Path, root: Path | None = None) -> list[Path]:
    """The checkout's own plugin directories the source did not name, sorted by name, and none at
    all when the list is exact (module docstring § Extras). `dirs` is what the source named. A
    directory counts as named when it is one of them or shares a name with one, since a switch is
    keyed by directory name and two directories of one name would be one switch."""
    if exact_list(env, config_path):
        return []
    root = checkout_plugins_dir() if root is None else root
    try:
        candidates = sorted(path for path in root.iterdir() if (path / ENTRY_MODULE).is_file())
    except OSError:  # no checkout beside this package (an installed wheel), or one that cannot be read
        return []
    named = {resolved(path) for path in dirs}
    names = {path.name for path in dirs}
    return [
        path
        for path in candidates
        if PLUGIN_NAME_RE.fullmatch(path.name) and path.name not in names and resolved(path) not in named
    ]


@dataclass(frozen=True)
class PluginSource:
    kind: str  # ENV | FILE | DEFAULTS | NONE
    dirs: list[Path]
    where: str = ""  # the file or directory the list was read from

    def describe(self) -> str:
        if self.kind == ENV:
            return f"env {PLUGINS_ENV}"
        if self.kind == FILE:
            return f"plugins.json ({self.where})"
        if self.kind == DEFAULTS:
            return f"checkout defaults ({self.where})"
        return "none: no plugins.json and no checkout beside this package"


def resolve_plugin_source(env: Mapping[str, str], config_path: Path, checkout: Path | None = None) -> PluginSource:
    """The dirs to mount and which source named them. Never raises: a corrupt `plugins.json`
    is still the operator's file, and mounts nothing (the core's rule)."""
    if env.get(PLUGINS_ENV):
        return PluginSource(ENV, discover_plugin_dirs(env, config_path, env_var=PLUGINS_ENV))
    if config_path.exists():
        return PluginSource(FILE, discover_plugin_dirs({}, config_path, env_var=PLUGINS_ENV), str(config_path))
    root = checkout_plugins_dir() if checkout is None else checkout
    dirs = default_plugin_dirs(root)
    return PluginSource(DEFAULTS, dirs, str(root)) if dirs else PluginSource(NONE, [])
