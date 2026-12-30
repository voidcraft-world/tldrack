"""The operator's settings for this plugin: `plugins.devices` of settings.json, read once at load.

The seam and its rules: owned by plugins/README.md — see the note there. What each key means is
this plugin's README § Settings, and only there; this module validates them. A key that fails
validation is logged and left at its default, and every default is the one that does less: off,
no lease readout, no jobs stream, no test gate, no cloud machines, no extra daemons or causes.

While the plugin is off, nothing past `enabled` is read: an off plugin resolves no command and
touches no file.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from devices_plugin.causes import CAUSES

PLUGIN_NAME = "devices"
ENABLE_HINT = f"set plugins.{PLUGIN_NAME}.enabled in settings.json, or press ENABLE on the Settings page's PLUGINS tab"

#: The placeholders a `jobs` command may carry: the host's hosts.json name, and the sample window.
HOST_PLACEHOLDER = "{host}"
SECONDS_PLACEHOLDER = "{seconds}"
#: Bounds on what a settings list may hold. A config file is the operator's, but a typo that
#: pastes a whole file into a list should not become a thousand-argument command.
MAX_JOBS_ARGS = 32
MAX_DAEMONS = 32
MAX_CAUSE_PATTERNS = 32
MAX_ITEM_CHARS = 512

Log = Callable[[str], None]


@dataclass(frozen=True)
class CloudCommands:
    """The operator's cloud tool (`cloud_view.py`), each command's first word resolved to an absolute path."""

    list_argv: tuple[str, ...]
    start_argv: tuple[str, ...]
    stop_argv: tuple[str, ...]


@dataclass(frozen=True)
class DevicesSettings:
    enabled: bool = False
    #: A Python file whose `status()` returns the resource lease (README § Settings, `lease`).
    lease: Path | None = None
    #: The jobs command, its first word resolved to an absolute path, placeholders intact.
    jobs: tuple[str, ...] | None = None
    #: The test gate's readout command, its first word resolved to an absolute path (`gate_view.py`).
    test_gate: tuple[str, ...] | None = None
    #: What lists, starts and stops the operator's rented machines (`cloud_view.py`).
    cloud: CloudCommands | None = None
    #: Command-line substrings of processes launchd adopts on purpose (`sessions.py`).
    daemons: tuple[str, ...] = ()
    #: Command-line substrings per cause, tried before the plugin's own (`causes.py`).
    causes: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


def read_settings(context: object, log: Log) -> DevicesSettings:
    """The validated settings for `context`'s host. A host without the seam, a reader that
    raises, or a value that is not an object all read as every key at its default."""
    reader = getattr(context, "plugin_settings", None)
    raw: object = {}
    if callable(reader):
        try:
            raw = reader(PLUGIN_NAME)
        except Exception:  # noqa: BLE001 — a broken seam costs the settings, never the plugin
            raw = {}
    return parse_settings(raw if isinstance(raw, Mapping) else {}, log)


def parse_settings(raw: Mapping, log: Log) -> DevicesSettings:
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        _reject(log, "enabled", "must be true or false; staying off")
        enabled = False
    if not enabled:
        return DevicesSettings()
    return DevicesSettings(
        enabled=True,
        lease=_lease(raw.get("lease"), log) if "lease" in raw else None,
        jobs=_jobs(raw.get("jobs"), log) if "jobs" in raw else None,
        test_gate=_test_gate(raw.get("test_gate"), log) if "test_gate" in raw else None,
        cloud=_cloud(raw.get("cloud"), log) if "cloud" in raw else None,
        daemons=_daemons(raw.get("daemons"), log) if "daemons" in raw else (),
        causes=_causes(raw.get("causes"), log) if "causes" in raw else {},
    )


def _reject(log: Log, key: str, why: str) -> None:
    log(f"  {PLUGIN_NAME}: plugins.{PLUGIN_NAME}.{key} {why}")


def _strings(value: object, limit: int) -> tuple[str, ...] | None:
    """A list of non-empty strings within the bounds, or None."""
    if not isinstance(value, list) or not value or len(value) > limit:
        return None
    if not all(isinstance(item, str) and item and len(item) <= MAX_ITEM_CHARS for item in value):
        return None
    return tuple(value)


def _lease(value: object, log: Log) -> Path | None:
    """An absolute path (after `~`) to an existing `.py` file. The bridge's working directory is
    wherever it was started from, so a relative path would name a different file each time."""
    if not isinstance(value, str) or not value.strip():
        _reject(log, "lease", "must be a path to a .py file; no lease readout")
        return None
    path = Path(value.strip()).expanduser()
    if not path.is_absolute():
        _reject(log, "lease", f"must be an absolute path (or start with ~), not {value!r}; no lease readout")
        return None
    if path.suffix != ".py" or not path.is_file():
        _reject(log, "lease", f"names no .py file at {path}; no lease readout")
        return None
    return path


def _jobs(value: object, log: Log) -> tuple[str, ...] | None:
    """The command as a list of words, one of them carrying `{host}`, its first word an
    executable. It is run directly, never through a shell, so a word is never re-split."""
    words = _strings(value, MAX_JOBS_ARGS)
    if words is None:
        _reject(log, "jobs", f"must be a list of 1–{MAX_JOBS_ARGS} non-empty strings; no jobs readout")
        return None
    if not any(HOST_PLACEHOLDER in word for word in words):
        _reject(log, "jobs", f"must name the host with {HOST_PLACEHOLDER} in one of its words; no jobs readout")
        return None
    return _command(words, "jobs", "No jobs readout", log)


def _test_gate(value: object, log: Log) -> tuple[str, ...] | None:
    words = _strings(value, MAX_JOBS_ARGS)
    if words is None:
        _reject(log, "test_gate", f"must be a list of 1–{MAX_JOBS_ARGS} non-empty strings; no test gate readout")
        return None
    return _command(words, "test_gate", "No test gate readout", log)


def _cloud(value: object, log: Log) -> CloudCommands | None:
    """All three commands or none: a machine that can be started here must be one that can be seen and stopped here."""
    if not isinstance(value, Mapping):
        _reject(log, "cloud", "must be an object of three commands: list, start and stop; no cloud machines")
        return None
    commands = []
    for key in ("list", "start", "stop"):
        words = _strings(value.get(key), MAX_JOBS_ARGS)
        if words is None:
            _reject(log, f"cloud.{key}", f"must be a list of 1–{MAX_JOBS_ARGS} non-empty strings; no cloud machines")
            return None
        command = _command(words, f"cloud.{key}", "No cloud machines", log)
        if command is None:
            return None
        commands.append(command)
    return CloudCommands(*commands)


def _command(words: tuple[str, ...], key: str, without: str, log: Log) -> tuple[str, ...] | None:
    """The command with its first word made absolute, or None when that is nothing to run."""
    program = _resolve(words[0])
    if program is None:
        _reject(
            log, key, f"runs {words[0]!r}, which is not an executable on the bridge's PATH; give its absolute path. {without}"
        )
        return None
    return (program, *words[1:])


def _resolve(program: str) -> str | None:
    """An absolute path to `program`: as given when it names a path, else found on PATH. A bridge
    started from a desktop launcher often has a shorter PATH than a login shell."""
    expanded = os.path.expanduser(program)
    if os.sep in expanded:
        path = Path(expanded)
        return str(path) if path.is_absolute() and path.is_file() and os.access(path, os.X_OK) else None
    found = shutil.which(expanded)
    return os.path.abspath(found) if found else None


def _daemons(value: object, log: Log) -> tuple[str, ...]:
    words = _strings(value, MAX_DAEMONS)
    if words is None:
        _reject(log, "daemons", f"must be a list of 1–{MAX_DAEMONS} non-empty strings; ignored")
        return ()
    return words


def _causes(value: object, log: Log) -> dict[str, tuple[str, ...]]:
    """`{cause: [substring, …]}`. A cause that does not validate is dropped alone: the rest still help."""
    if not isinstance(value, Mapping):
        _reject(log, "causes", f"must be an object of lists, by cause ({', '.join(CAUSES)}); ignored")
        return {}
    patterns = {}
    for cause, markers in value.items():
        words = _strings(markers, MAX_CAUSE_PATTERNS)
        if cause not in CAUSES:
            _reject(log, "causes", f"has no cause {str(cause)[:MAX_ITEM_CHARS]!r} (they are {', '.join(CAUSES)}); ignored")
        elif words is None:
            _reject(log, f"causes.{cause}", f"must be a list of 1–{MAX_CAUSE_PATTERNS} non-empty strings; ignored")
        else:
            patterns[cause] = words
    return patterns
