"""Live launch defaults, owned by the settings page rather than account identity.

`profile-launch-settings.json` overlays model/reasoning on profiles.json for future launches.
A null field inherits the profile's arguments (then the CLI's own settings). Explicit launch
models outrank these defaults. Running processes and headless calls are untouched. Saving
replaces the sidecar atomically before publishing memory; the shared registry used by /spawn,
worktrees and restores sees the new defaults immediately, without reloading account roots or
triggering the code freshness watcher. RESET removes the override, never the profile's args.

The picker suggests Claude family aliases and each Codex account's listed models. The cache is
optional and can lag the CLI, so custom ids remain valid and only the CLI decides availability. Unknown file
entries are kept for profiles absent from this bridge. An unreadable file blocks saves and
launches until repaired, rather than silently launching with a different model or effort.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING

from voidcraft_world_bridge.shape import typed

from tldrack import paths
from tldrack.profiles import MODEL_FAMILIES

if TYPE_CHECKING:
    from tldrack.profiles import Profile

REASONING_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent")
CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")
CACHE_LIMIT = 4 * 1024 * 1024
MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
KINDS = ("claude", "codex")
#: The two defaults in words, for `settings_catalogue.py`: `(title, what it does)`.
SETTING_WORDS = {
    "model": ("model", "The model a new session of this profile starts with. Running sessions keep theirs."),
    "reasoning_effort": (
        "effort",
        "The reasoning effort a new session of this profile starts with. Running sessions keep theirs.",
    ),
}
SETTING_COST = "A larger model or a higher effort uses more of this account's plan in every session it starts."


def codex_models(root: str | None) -> list[dict]:
    """Read only picker fields. Never send cache identity, prompts or hidden models to the page."""
    if not root:
        return []
    path = Path(root) / "models_cache.json"
    try:
        if not path.is_file() or path.is_symlink():
            return []
        with path.open("rb") as handle:
            raw = handle.read(CACHE_LIMIT + 1)
        if len(raw) > CACHE_LIMIT:
            return []
        data = typed(json.loads(raw), dict, {})
    except (OSError, ValueError, RecursionError):
        return []
    models: dict[str, dict] = {}
    for entry in typed(data.get("models"), list, []):
        row = typed(entry, dict, {})
        slug = typed(row.get("slug"), str, "")
        if row.get("visibility") != "list" or not MODEL_RE.fullmatch(slug) or slug in models:
            continue
        levels = typed(row.get("supported_reasoning_levels"), list, [])
        offered = [typed(level, dict, {}).get("effort") for level in levels]
        models[slug] = {"id": slug, "efforts": [value for value in REASONING_EFFORTS if value in offered]}
    return list(models.values())


def clean_defaults(body: object, kind: str | None = None) -> dict:
    data = typed(body, dict, {})
    if set(data) != {"model", "reasoning_effort"}:
        raise ValueError("Provide model and reasoning_effort, using null to inherit profile defaults")
    model, effort = data.get("model"), data.get("reasoning_effort")
    if model is not None and (not isinstance(model, str) or not MODEL_RE.fullmatch(model)):
        raise ValueError("Model must be an id of at most 128 letters, digits or . _ : / -")
    allowed = CLAUDE_EFFORTS if kind == "claude" else REASONING_EFFORTS
    if effort is not None and (not isinstance(effort, str) or effort not in allowed):
        raise ValueError("Choose a supported reasoning effort or null for the profile default")
    return {"model": model, "reasoning_effort": effort}


def launch_flags(args: tuple[str, ...], kind: str) -> Iterator[tuple[int, int, str, str]]:
    """Yield the positions and values of exactly the flags an override would replace."""
    flags = ("--model", "-m", "-c", "--config") if kind == "codex" else ("--model", "--effort")
    index = 0
    while index < len(args) and args[index] != "--":
        arg = args[index]
        start = index
        index += 1
        key, _, value = arg.partition("=")
        if arg in flags:
            if index == len(args) or args[index] == "--":
                break
            value = args[index]
            index += 1
        elif kind == "codex" and arg.startswith(("-m", "-c")):
            key, value = arg[:2], arg[2:].removeprefix("=")
        if key == "--model" or (kind == "codex" and key == "-m"):
            yield start, index, "model", value
        elif kind == "claude" and key == "--effort":
            yield start, index, "effort", value
        elif kind == "codex" and key in ("-c", "--config"):
            name, _, setting = value.partition("=")
            field = {"model": "model", "model_reasoning_effort": "effort"}.get(name.strip().strip("\"'"))
            if field:
                yield start, index, field, setting.strip().strip("\"'")


def override_args(args: tuple[str, ...], kind: str, model: str | None, effort: str | None) -> tuple[str, ...]:
    kept: list[str] = []
    cursor = 0
    for start, end, field, _ in launch_flags(args, kind):
        if (model if field == "model" else effort) is not None:
            kept.extend(args[cursor:start])
            cursor = end
    stop = args.index("--") if "--" in args else len(args)
    kept.extend(args[cursor:stop])
    if model is not None:
        kept.extend(("--model", model))
    if effort is not None:
        kept.extend(("--effort", effort) if kind == "claude" else ("-c", f'model_reasoning_effort="{effort}"'))
    return (*kept, *args[stop:])


def profile_defaults(profile: Profile) -> dict[str, str]:
    return {field: value for _, _, field, value in launch_flags(profile.args, profile.kind) if MODEL_RE.fullmatch(value)}


class ProfileLaunchSettings:
    def __init__(self, profiles: list[Profile], path: Path | None = None):
        self.path = path or paths.config_file("profile-launch-settings.json")
        self._profiles = {profile.id: profile for profile in profiles if profile.kind in KINDS}
        self._lock = RLock()
        self._overrides: dict[str, dict] = {}
        self.error: str | None = None
        try:
            data = typed(json.loads(self.path.read_text()), dict, {})
            if data.get("version") != 1 or not isinstance(data.get("profiles"), dict):
                raise ValueError("Invalid launch defaults")
            self._overrides = {
                key: clean_defaults(value, self._profiles[key].kind if key in self._profiles else None)
                for key, value in data["profiles"].items()
            }
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            self.error = "Could not read profile-launch-settings.json. Repair that file and restart the bridge before launching."

    def apply(self, profile: Profile, *, explicit_model: bool = False) -> Profile:
        with self._lock:
            values = self._overrides.get(profile.id)
            if not values or profile.kind not in KINDS:
                return profile
            model = None if explicit_model else values["model"]
            effort = values["reasoning_effort"]
            defaults = profile_defaults(profile)
            parts = (model or defaults.get("model") or profile.model_label, effort or defaults.get("effort"))
            label = " · ".join(value for value in parts if value) or None
            return replace(profile, args=override_args(profile.args, profile.kind, model, effort), model_label=label)

    def view(self) -> dict:
        with self._lock:
            overrides = self._overrides
        catalogs: dict[str | None, list[dict]] = {}
        rows = []
        for profile in self._profiles.values():
            claude = profile.kind == "claude"
            if not claude and profile.config_dir not in catalogs:
                catalogs[profile.config_dir] = codex_models(profile.config_dir)
            defaults = profile_defaults(profile)
            rows.append(
                {
                    "id": profile.id,
                    "label": profile.label,
                    "kind": profile.kind,
                    "profile_model_label": profile.model_label,
                    "default_model": defaults.get("model"),
                    "default_effort": defaults.get("effort"),
                    "models": [{"id": family, "efforts": []} for family in MODEL_FAMILIES]
                    if claude
                    else catalogs[profile.config_dir],
                    "efforts": list(CLAUDE_EFFORTS if claude else REASONING_EFFORTS),
                    **overrides.get(profile.id, {"model": None, "reasoning_effort": None}),
                }
            )
        return {"profiles": rows, "reasoning_efforts": list(REASONING_EFFORTS), "error": self.error}

    def save(self, body: object) -> dict:
        data = typed(body, dict, {})
        profile_id = data.get("profile")
        if not isinstance(profile_id, str) or profile_id not in self._profiles:
            raise ValueError("Choose a Claude or Codex launch profile")
        values = clean_defaults({key: value for key, value in data.items() if key != "profile"}, self._profiles[profile_id].kind)
        with self._lock:
            if self.error:
                raise ValueError(self.error)
            updated = {**self._overrides, profile_id: values}
            if all(value is None for value in values.values()):
                updated.pop(profile_id)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            name = None
            try:
                fd, name = tempfile.mkstemp(dir=self.path.parent, prefix="profile-launch-", suffix=".tmp")
                with os.fdopen(fd, "w") as handle:
                    json.dump({"version": 1, "profiles": updated}, handle, indent=2)
                    handle.write("\n")
                os.replace(name, self.path)
            finally:
                if name is not None:
                    Path(name).unlink(missing_ok=True)
            self._overrides = updated
        return self.view()
