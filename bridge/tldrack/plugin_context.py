"""The context this bridge hands its plugins: the core's `PluginContext` plus what an operator set.

The core guarantees `status_port` and `log` and nothing about settings, so the two operator facts a
plugin may need ride on a host-side subclass instead of a core release. Plugins read both with
`getattr` and keep a safe default when a host lacks them; the contract is owned by
plugins/README.md § What the context carries — see the note there.

- `plugin_settings(name)`: the `plugins.<name>` object of settings.json, `{}` when unset, a fresh
  copy per call (settings.py `Settings.plugin_settings`). One key may come from the Settings page
  instead: `enabled: true`, for a gated plugin the operator said yes to there, and only while
  settings.json says nothing about `enabled` for it. Owned by features.py — see the note there.
- `allowed_origins`: the origins settings.json lists, in the browser's spelling, and nothing the
  operator did not write: a plugin that widened its policy with this set must not learn to trust a
  page the operator never named. The bridge's own pages are not in it; a plugin derives those from
  the ports it is handed.
- `feature_on(key)`: whether one of the bridge's own switches is on now (`features.py` `BRIDGE_FEATURES`), for a
  plugin's part that has a row on the Settings page. False on a bridge that was given no switches.
- `turn_addressees()`: who each Laya verdict's turn was for, the operator or another agent
  (`ledger/addressee.py` `Addressees`), or None while the session ledger cannot say. The `laya` plugin
  drops the agents' turns from its REVIEW deck; the rule is owned by ledger/addressee.py — see the note there.
- `tree_use(repo_key, trees)`: who is using each worktree, as this bridge knows it: its sessions, when an agent last
  worked there, and the unfinished LEAD run that owns its branch. None while the bridge cannot say. The `worktree`
  plugin's automatic cleanup asks it before it removes a tree, and its dirty tier asks `tree_use.seen_live(paths)`,
  when a session was last seen in each, before it puts one off. Owned by tree_use.py — see the note there.
- `operator_refusal(headers)`: why a request is not the operator's own press, or None when it is. A plugin asks it before
  an action that is the operator's alone, one that spends their money for instance. It refuses everybody on a bridge
  that was given no secret. What proves a press: owned by decision_secret.py — see the note there.
- `subscription_calls`: how a plugin asks Claude something in the background, on the operator's subscription or not at all.
  None on a bridge that was given none. Owned by subscription_calls.py — see the note there.
- `offer_settings(name, read)`: the plugin's own settings, for the list that agents read and may ask to change. Only the
  operator's decision applies one. What an entry holds: owned by settings_catalogue.py `SettingOffers` — see the note there.
- `saved_directories()`: the folders the operator saved on Settings, Directories, each `{"label", "path"}`, as they are
  now; `[]` while the list cannot be read. Owned by launch_directories.py — see the note there.
- `changed(domain)`: what the plugin's answers say is not what it was, so the pages read it again now and not at their
  next poll. After the commit, and only for a real change. Owned by events.py `ChangeHints` — see the note there.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from voidcraft_world_bridge.plugins import PluginContext

from tldrack import features
from tldrack.decision_secret import NO_OPERATOR_PROOF
from tldrack.settings import Settings
from tldrack.subscription_calls import SubscriptionCalls
from tldrack.tree_use import TreeUse


@dataclass(frozen=True)
class RackPluginContext(PluginContext):
    allowed_origins: frozenset[str] = frozenset()
    operator_settings: Settings = field(default_factory=Settings, repr=False)
    turn_addressees: Callable[[], Any] | None = field(default=None, repr=False)
    feature_on: Callable[[str], bool] = field(default=lambda _key: False, repr=False)
    tree_use: TreeUse | None = field(default=None, repr=False)
    operator_refusal: Callable[[Mapping[str, str]], str | None] = field(default=lambda _headers: NO_OPERATOR_PROOF, repr=False)
    subscription_calls: SubscriptionCalls | None = field(default=None, repr=False)
    offer_settings: Callable[[str, Callable[[], list[dict]]], None] = field(default=lambda _name, _read: None, repr=False)
    code_lookup: Callable[[str, str, bool, bool], dict] | None = field(default=None, repr=False)
    saved_directories: Callable[[], list[dict[str, str]]] = field(default=list, repr=False)
    changed: Callable[[str], None] = field(default=lambda _domain: None, repr=False)
    #: The gated plugins switched on from the Settings page, read once when the context is built:
    #: a yes saved after this start waits for the next one, as the plugin's own setting does.
    page_enabled: frozenset[str] = field(default_factory=features.page_enabled, repr=False)

    def plugin_settings(self, name: str) -> dict[str, Any]:
        settings = self.operator_settings.plugin_settings(name)
        if name in self.page_enabled and "enabled" not in settings:
            settings["enabled"] = True
        return settings


def unclaimed_settings(settings: Settings, mounted: object) -> list[str]:
    """Plugin names with settings that no mounted plugin answers to: a typo, or a plugin that
    failed to load. Echoed at startup, never an error, because a plugin may be off on purpose."""
    names = set(mounted) if mounted is not None else set()
    return sorted(name for name in settings.plugins if name not in names)
