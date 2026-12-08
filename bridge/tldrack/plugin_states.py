"""What became of each plugin directory at this start: loaded, idle, off, failed or skipped.

The Settings page's PLUGINS tab draws one row per plugin directory the bridge knows, and the
operator's first question about a row is whether the plugin is running. Three owners each hold a
part of that answer, and none holds all of it:

- `features.py` knows which directories were handed to the loader (`mountable`) and which were
  held back because their switch is off;
- the core's loader knows what happened to each directory it was handed (`registry.diagnostics`,
  one entry per directory, in order), but names a loaded plugin by its `PLUGIN_NAME` and a failed
  one by its directory, and never hears of a directory that was switched off;
- `sys.modules` ties a directory to the `PLUGIN_NAME` its entry module declared.

This module joins the three, keyed by DIRECTORY NAME, because that is the name a switch has
(`plugin:<directory name>`).

THE JOIN IS CHECKED, NEVER ASSUMED. The loader's list is trusted only when it has exactly one
entry per directory handed over and every pair agrees: a failed entry names the directory, and a
loaded or skipped entry names the `PLUGIN_NAME` that directory's module declared. Anything else
(a core that predates the list, a list of another length, a pair that disagrees) falls back to
the rule the code watch already uses (`freshness.mounted_plugin_dirs`): a directory whose plugin
is in the registry is `loaded`, and any other directory that was handed over is `failed`, with
no error to show. A wrong reason is worse than none.

MOUNTED IS NOT ALWAYS RUNNING (`idle`). A plugin that reaches other machines or spends a model call
keeps a setting of its own, `plugins.<name>.enabled` in the operator's `settings.json`, and while
that is not true it mounts and does nothing: no routes, every request a 404 (coordinator and
devices; `plugins/README.md` owns the contract). Such a plugin says so with an `enabled` attribute
that is False, and its row is `idle`, not `loaded`: a `✓` beside a plugin that answers nothing
would be the page lying. The row says which setting is missing, and for the checkout's own two it
offers the press that stands in for it (`features.py` owns the row's `needs_setting` and
`enable_key`, and why no page writes that file).

A DIRECTORY NAMED TWICE IS ONE DIRECTORY. The loader mounts it once and skips the repeat for its
taken name, so its list has two entries for one path. The first one is what became of the
directory; the repeat says nothing new about it and must not turn a mounted plugin into a skipped one.

It reads; it mounts nothing and decides nothing. Pure apart from `sys.modules`.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from voidcraft_world_bridge.plugins import plugin_module_name

from tldrack.freshness import mounted_plugin_dirs

LOADED, IDLE, OFF, FAILED, SKIPPED = "loaded", "idle", "off", "failed", "skipped"
#: The states of a directory whose plugin is in the registry.
MOUNTED = (LOADED, IDLE)
#: An error is an exception's class name, and a skip's is a plugin name: both short. Capped anyway,
#: because the words reach a page.
ERROR_CHARS = 80


@dataclass(frozen=True)
class MountPlan:
    """What one start decided, before the loader ran (`features.py` `mountable` builds it)."""

    #: The directories the source named (`plugin_sources.py`), in its order.
    offered: tuple[Path, ...]
    #: The checkout's own plugins the source did not name: off until switched on.
    extras: tuple[Path, ...]
    #: What was handed to the loader, in order: the offered ones that are on, then the extras that are.
    mounting: tuple[Path, ...]


@dataclass(frozen=True)
class PluginState:
    state: str  # LOADED | IDLE | OFF | FAILED | SKIPPED
    #: FAILED: the exception's class name (the full line is in the bridge's log), or None when the
    #: loader's list could not be trusted. SKIPPED: the plugin name another directory already took.
    error: str | None = None
    #: LOADED, IDLE: the name it mounted under, `/plugin/<mounted_as>/…`, which is also the name of
    #: its object in `settings.json` (`plugins.<mounted_as>`). It is the module's `PLUGIN_NAME`,
    #: which need not be the directory's name.
    mounted_as: str | None = None


def declared_name(directory: Path) -> str | None:
    """The `PLUGIN_NAME` the entry module of `directory` declared, or None when it is not imported."""
    name = getattr(sys.modules.get(plugin_module_name(directory)), "PLUGIN_NAME", None)
    return name if isinstance(name, str) else None


def short(text: object) -> str | None:
    return text[:ERROR_CHARS] if isinstance(text, str) and text else None


def mounted_state(name: str | None, registry: Mapping[str, object]) -> PluginState:
    """A directory whose plugin is in the registry under `name`: loaded, or idle when the plugin
    itself says its own setting keeps it off (module docstring § Mounted is not always running).
    Only an `enabled` that IS False counts: a plugin with no such attribute is simply loaded."""
    try:
        idle = name is not None and getattr(registry.get(name), "enabled", None) is False
    except Exception:  # noqa: BLE001 — `enabled` may be a property of a plugin this bridge did not write
        idle = False
    return PluginState(IDLE if idle else LOADED, mounted_as=name)


def from_diagnostics(mounting: tuple[Path, ...], registry: Mapping[str, object]) -> dict[Path, PluginState] | None:
    """Each handed-over directory's state from the loader's own list, or None when the list cannot
    be tied to the directories (module docstring § The join is checked)."""
    diagnostics = getattr(registry, "diagnostics", None)
    if not isinstance(diagnostics, list) or len(diagnostics) != len(mounting):
        return None
    read: dict[Path, PluginState] = {}
    for directory, entry in zip(mounting, diagnostics):
        if not isinstance(entry, dict):
            return None
        state = entry.get("state")
        if state == FAILED:
            if entry.get("entry") != directory.name:
                return None
            read.setdefault(directory, PluginState(FAILED, error=short(entry.get("error"))))
            continue
        name = entry.get("plugin")
        if state not in (LOADED, SKIPPED) or not isinstance(name, str) or name != declared_name(directory):
            return None
        if state == LOADED and name not in registry:
            return None
        # `setdefault`: the first entry of a directory stands (module docstring § A directory named twice).
        read.setdefault(directory, mounted_state(name, registry) if state == LOADED else PluginState(SKIPPED, error=short(name)))
    return read


def from_registry(mounting: tuple[Path, ...], registry: Mapping[str, object]) -> dict[Path, PluginState]:
    """The fallback: which handed-over directories have their plugin in the registry. It cannot
    tell a built-in's name from a directory's, so a directory that lost its name to a built-in
    reads as loaded here; the loader's list is what tells them apart."""
    mounted = set(mounted_plugin_dirs(list(mounting), registry, claimed=set()))
    return {
        directory: mounted_state(declared_name(directory), registry) if directory in mounted else PluginState(FAILED)
        for directory in mounting
    }


def directory_states(plan: MountPlan, registry: Mapping[str, object]) -> dict[Path, PluginState]:
    read = from_diagnostics(plan.mounting, registry)
    if read is None:
        read = from_registry(plan.mounting, registry)
    return {directory: read.get(directory, PluginState(OFF)) for directory in (*plan.offered, *plan.extras)}


def mount_states(plan: MountPlan, registry: Mapping[str, object]) -> dict[str, PluginState]:
    """Every directory of the plan → what became of it, keyed by directory name. Two directories of
    one name share one switch, so they share one row: the first one's state stands."""
    states: dict[str, PluginState] = {}
    for directory, state in directory_states(plan, registry).items():
        states.setdefault(directory.name, state)
    return states


def builtin_names(plan: MountPlan, registry: Mapping[str, object]) -> list[str]:
    """The registry's names that no loaded directory accounts for: the plugins this bridge mounts
    itself, which have no directory and so no switch. In registry order."""
    mounted = {state.mounted_as for state in directory_states(plan, registry).values() if state.state in MOUNTED}
    return [name for name in registry if name not in mounted]
