"""A sealed dev rack: one bridge that shares nothing with the operator's, started, reported on and
stopped by this script alone. Every check that needs a running rack calls it, so the seal is
written once, here.

    python3 scripts/dev_rack.py start [--root DIR]     # prints the root; the record is <root>/rack.json
    python3 scripts/dev_rack.py status --root DIR      # what it holds: ports, owner, sessions
    python3 scripts/dev_rack.py again --root DIR       # its bridge alone: stopped, and started as it was
    python3 scripts/dev_rack.py stop --root DIR
    python3 scripts/dev_rack.py run -- <command…>      # start, run the command inside the seal, stop
    python3 scripts/dev_rack.py selftest               # prove the seal on this machine

WHAT THE SEAL IS. The operator's live rack is the bridge on 7681 and 7682, its three directories of
config, state and data, and the DEFAULT tmux server, whose every session is a row on their page. A
dev rack that shares any one of those puts rows on that page, reads their accounts, or stops their
bridge. So a sealed rack gets (`sealed_env`):

- its own two ports, 7781 and 7791 by default, and never 7681 or 7682;
- its own config, state and data directories, fresh, under one root, the worktree plugin's state included;
- its own `TMUX_TMPDIR`, which gives it a tmux server of its own: tmux puts every socket, the
  default one and each `-L` one, under that directory. The bridge keeps the variable
  (`bridge/tldrack/ensure.py` `KEEP_ENV`), so every session it spawns lands there;
- none of the caller's `TLDRACK_*` or `VOIDCRAFT_BRIDGE_*` variables (an agent's shell carries a
  `TLDRACK_PATHS_FILE` that maps the live directories back in), and no `TMUX`: tmux reads its
  socket from `TMUX` before `TMUX_TMPDIR`, so an agent's pane would reach the live server.

Its config (`write_config`) names one launch profile, of kind `shell`, so `+ NEW` can never start a
logged-in agent; only plugins that bind no port of their own (phone-link binds 7683, which the live
rack holds); no settings file, so no supervisor app is ever asked to start it; and the loops that
would read this machine's own history switched off (`SEALED_FEATURES_OFF`).

WHAT IT MAY STOP. Only what it started: `start` refuses while anything listens on either port, and
never adopts or stops it. `stop` runs `tldrack kill` with both ports named only while no listener on
either port lies outside the sealed tmux server's bridge pane (`foreign_ports`), then kills the tmux
servers whose sockets sit inside the sealed `TMUX_TMPDIR`. Nothing else is ever signalled. `again` runs the same `tldrack kill`
on the same proof, and leaves every session alone. Unlike the restart a page asks for, nothing that is busy holds it.

WHY START PROVES THE BRIDGE IS ITS OWN. The dev ports are shared with other callers' sealed racks,
and `tldrack up` answers at once when a bridge is already up on its port. A rack that takes the ports
in the gap between `start`'s port check and its `up` would be reported as started: the caller then
measures, drives or tests someone else's rack and believes it is its own (step 5.1's speed harness
was answered so). So `start` returns only once the listener on each of its two ports descends from
its own bridge pane (`require_own`, the same proof `stop` makes before it kills anything), and
refuses otherwise, having stopped only its own tmux server.

WHY TWO STARTS CANNOT INTERLEAVE. Proving ownership after the fact catches the theft; the start lock
(`start_lock`) prevents it between two `start`s on one machine. Each holds an advisory `flock` on one
file per port pair from the port check until `up` has returned and ownership is proven, so only one
of them can be between "the ports are free" and "the ports are mine". It is released then, never held
for the rack's life: from there on a held port is the lock. A second `start` waits a bounded time,
then refuses naming the holder; nothing ever breaks the lock (the kernel drops it when its holder
exits). The file lives in the system temp directory, `/tmp` where there is one, because a caller's
own `TMPDIR` can be private to its session, and a lock no one else opens locks nothing.

THE TIGHTER SEAL (`Seal`, off by default). A rack that a measurement fills by the hundred takes three more things from its
caller: the directory its bridge starts in, which must lie under the root; its launch profiles; and `isolated`, which builds
the environment from a short list (`ISOLATED_KEEPS`) and gives the rack a home directory of its own. The seal above only
takes away what names the live rack. An isolated one also holds no login, no token, no SSH agent, no git identity and no
shell or tmux startup file of the operator's, so a program in it that looks one up finds none.

WHY THE SELFTEST HAS AN OUTER SERVER. `selftest` runs the whole rack under a second throwaway
`TMUX_TMPDIR` that stands in for the default server, with a decoy session in it. A broken seal then
lands on that stand-in, where the test sees it, and never on the operator's real one.

Stdlib only: it runs in the root's test job, before any project is installed.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGINS_DIR = ROOT / "plugins"

#: The live rack's ports: ttyd, then the status listener. A sealed rack never takes either.
LIVE_PORTS = (7681, 7682)
DEV_PORT, DEV_STATUS_PORT = 7781, 7791

#: The four directories of a sealed rack, by the variable that names each, and its folder under the root.
SEALED_DIRS = {
    "TLDRACK_CONFIG_DIR": "config",
    "TLDRACK_STATE_DIR": "state",
    "TLDRACK_DATA_DIR": "data",
    "TMUX_TMPDIR": "tmux",
}
#: Inherited variables a sealed rack never sees (module docstring § WHAT THE SEAL IS).
SHED_PREFIXES = ("TLDRACK_", "VOIDCRAFT_BRIDGE_")
SHED_NAMES = ("TMUX", "TMUX_PANE")

#: The plugins a sealed rack mounts, in mount order: the checkout's default-on set without phone-link.
SEALED_PLUGINS = ("worktree", "agent-canvas", "claude-skills", "laya", "code-map")
#: A plugin whose source starts a listener: it binds a fixed port of its own, which the live rack holds.
LISTENER_RE = re.compile(
    r"^\s*(from\s+http\.server\s+import\s+.*HTTPServer|import\s+socketserver|from\s+socketserver\s+import)"
    r"|\.listen\(|start_server\(|create_server\(",
    re.MULTILINE,
)
#: The bridge loops that read this machine beyond the rack: the ledger folds every transcript on it,
#: the cross-check runs each Claude account's CLI. Off in `features.json`, whose shape
#: `bridge/tldrack/features.py` owns.
SEALED_FEATURES_OFF = ("ledger_ingest", "public_status", "code_watch")
SHELL_PROFILE = {"id": "shell", "label": "SHELL", "kind": "shell"}

#: All an isolated rack takes from its caller (module docstring § THE TIGHTER SEAL): where the programs are, who the user is
#: to the system, and how text is written. A name that can carry a secret or point at a login is never added here.
ISOLATED_KEEPS = ("PATH", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "TMPDIR", "__CF_USER_TEXT_ENCODING")
#: An isolated rack's home directory, under its root.
ISOLATED_HOME = "home"

RECORD_FILE = "rack.json"
#: macOS caps a Unix socket path at 104 bytes; the longest socket a rack makes is the bridge's own.
SOCKET_PATH_MAX = 100
DECOY_SESSION = "dev-rack-decoy"
PROBE_SESSION = "dev-rack-probe"
PORT_FREE_SECONDS = 10.0
#: How long a second `start` waits for the start lock: past one holder's worst case, which is `up`
#: (its default timeout, plus the 30 s `start` allows it) and then a failed start's `stop` (`tldrack
#: kill`'s 60 s and the port wait). Past it the holder is wedged, and that is the operator's to read.
START_LOCK_WAIT_SECONDS = 240.0
LOCK_POLL_SECONDS = 0.25


class RackError(RuntimeError):
    """A sealed rack refused to start, or could not prove it stopped."""


@dataclass(frozen=True)
class Seal:
    """What a caller asks of a rack beyond the default seal (module docstring § THE TIGHTER SEAL). `plugins_dir`: where its plugins
    are, for a bridge of another checkout: with this one's it would be neither product."""

    start_dir: Path | None = None
    profiles: tuple[Mapping[str, str], ...] = (SHELL_PROFILE,)
    isolated: bool = False
    plugins_dir: Path = PLUGINS_DIR


# -- the seal ------------------------------------------------------------------


def sealed_dirs(root: Path) -> dict[str, Path]:
    """The four directories of the rack at `root`, by the variable that names each. Pure."""
    return {name: root / folder for name, folder in SEALED_DIRS.items()}


def tmux_socket_dir(tmux_tmpdir: Path) -> Path:
    """Where tmux keeps its sockets under a `TMUX_TMPDIR`: `tmux-<uid>`, tmux's own layout."""
    return tmux_tmpdir / f"tmux-{os.getuid()}"


def bridge_socket(status_port: int) -> str:
    """The tmux `-L` name of the bridge on `status_port`: `bridge/tldrack/ensure.py` owns it."""
    return f"tldrack-bridge-{status_port}"


def is_inside(path: Path, root: Path) -> bool:
    """Does `path` lie under `root`, links followed?"""
    return Path(root).resolve() in Path(path).resolve().parents


def refuse_live_ports(port: int, status_port: int) -> None:
    taken = sorted({port, status_port} & set(LIVE_PORTS))
    if taken:
        raise RackError(f"port {taken[0]} is the live rack's: a sealed rack uses others (default {DEV_PORT}/{DEV_STATUS_PORT})")
    if port == status_port:
        raise RackError(f"the ttyd port and the status port must differ (both {port})")


def sealed_env(
    root: Path,
    port: int = DEV_PORT,
    status_port: int = DEV_STATUS_PORT,
    *,
    base: Mapping[str, str] | None = None,
    fresh: bool = True,
) -> dict[str, str]:
    """The whole environment of a rack that shares nothing: `base` (default this process's) without
    the shed variables, plus four directories under `root` and the two ports. With `fresh`, the
    directories are made here and must not hold anything yet; without it they must already exist
    (`stop` and `run` rebuild the environment of a rack that is up)."""
    refuse_live_ports(port, status_port)
    root = Path(root).resolve()
    dirs = sealed_dirs(root)
    longest = tmux_socket_dir(dirs["TMUX_TMPDIR"]) / bridge_socket(status_port)
    if len(os.fsencode(longest)) > SOCKET_PATH_MAX:
        raise RackError(f"the root is too deep for a tmux socket ({longest}): pick a shorter --root")
    for name, path in dirs.items():
        if fresh:
            if path.exists() and (not path.is_dir() or any(path.iterdir())):
                raise RackError(f"{name} would be {path}, which is not a fresh directory")
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
        elif not path.is_dir():
            raise RackError(f"{name} directory {path} is missing: is {root} a sealed rack's root?")
    source = os.environ if base is None else base
    env = {key: value for key, value in source.items() if not key.startswith(SHED_PREFIXES) and key not in SHED_NAMES}
    env.update({name: str(path) for name, path in dirs.items()})
    # The worktree plugin finds its state by this name alone. Without it a sealed rack writes the operator's own.
    env["TLDRACK_WORKTREE_PATH"] = str(dirs["TLDRACK_STATE_DIR"] / "worktree-prs.json")
    env["TLDRACK_PORT"] = str(port)
    env["TLDRACK_STATUS_PORT"] = str(status_port)
    return env


def isolated_base(root: Path, source: Mapping[str, str]) -> dict[str, str]:
    """The environment `sealed_env` starts from for an isolated rack: `ISOLATED_KEEPS` out of `source`, and a home directory
    under `root`. Git reads no system file and never asks at a terminal. Pure."""
    kept = {name: source[name] for name in ISOLATED_KEEPS if name in source}
    home = Path(root).resolve() / ISOLATED_HOME
    return {**kept, "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}


# The walk a plugin's source is read by when git cannot list it: never into a virtualenv, a package
# cache or a hidden directory, where a dependency's own server (the core bridge's, in a plugin's
# `.venv`) would be taken for the plugin's.
WALK_SKIPS = frozenset({"site-packages", "node_modules", "__pycache__"})

# The variables that point git at a repository other than the one around its working directory.
GIT_LOCATION_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY")


def git_listed_files(plugin: Path) -> list[Path] | None:
    """The files git holds under `plugin`, relative to it: every tracked one, wherever it sits
    (one force-added under `.venv/` included), and every untracked one git does not ignore, so a
    listener in a file not yet added is still read. None when git cannot answer or tracks nothing
    there (no git, not a checkout, a released copy, a test's temp directory)."""
    env = {key: value for key, value in os.environ.items() if key not in GIT_LOCATION_VARS}
    try:
        tracked = subprocess.run(
            ["git", "-C", str(plugin), "ls-files", "-z", "--cached", "--", "."],
            capture_output=True,
            env=env,
            timeout=30,
            check=False,
        )
        if tracked.returncode != 0 or not tracked.stdout.strip(b"\0"):
            return None
        untracked = subprocess.run(
            ["git", "-C", str(plugin), "ls-files", "-z", "--others", "--exclude-standard", "--", "."],
            capture_output=True,
            env=env,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if untracked.returncode != 0:
        return None
    names = {os.fsdecode(name) for name in (tracked.stdout + b"\0" + untracked.stdout).split(b"\0") if name}
    return [Path(name) for name in sorted(names)]


def walked_files(plugin: Path) -> list[Path]:
    """The files under `plugin`, relative to it, skipping hidden directories and `WALK_SKIPS`."""
    found = []
    for top, dirs, files in os.walk(plugin):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in WALK_SKIPS)
        found += [(Path(top) / name).relative_to(plugin) for name in sorted(files)]
    return found


def plugin_sources(plugin: Path) -> list[Path]:
    """The plugin's own Python source, its tests aside, relative to `plugin`.

    WHY GIT FIRST. A plugin's virtualenv (`uv sync`, or `scripts/typecheck.py`) holds the core
    bridge's `server.py`, whose listener a plain `rglob` took for the plugin's own, so every sealed
    rack refused. Git's list is what the plugin IS: a virtualenv is ignored (it writes its own
    `.gitignore`), while a file the plugin tracks is read wherever it sits, so naming a source
    directory `.venv` hides nothing. Without git there is no such list, and the walk skips by name
    (`walked_files`): weaker, so it is only the fallback."""
    listed = git_listed_files(plugin)
    files = walked_files(plugin) if listed is None else listed
    return [f for f in files if f.suffix == ".py" and "tests" not in f.parts and (plugin / f).is_file()]


def listening_plugins(plugins_dir: Path = PLUGINS_DIR) -> set[str]:
    """Each plugin under `plugins_dir` whose own source (`plugin_sources`) starts a listener."""
    found = set()
    for plugin in sorted(p for p in plugins_dir.iterdir() if p.is_dir()):
        for source in plugin_sources(plugin):
            if LISTENER_RE.search((plugin / source).read_text(errors="replace")):
                found.add(plugin.name)
                break
    return found


def write_config(
    root: Path, plugins_dir: Path = PLUGINS_DIR, *, profiles: Sequence[Mapping[str, str]] = (SHELL_PROFILE,)
) -> dict[str, Path]:
    """Write the sealed rack's config files into `<root>/config`; returns them by name. Refuses a
    sealed plugin that is missing or that starts a listener of its own, and a profile whose account
    lies outside the root: that one is somebody's."""
    outside = [p["id"] for p in profiles if "config_dir" in p and not is_inside(Path(p["config_dir"]), Path(root))]
    if outside or not profiles:
        raise RackError(f"a sealed profile's account is outside the root: {', '.join(outside) or 'no profile at all'}")
    config = sealed_dirs(Path(root).resolve())["TLDRACK_CONFIG_DIR"]
    config.mkdir(parents=True, exist_ok=True, mode=0o700)
    listening = listening_plugins(plugins_dir) & set(SEALED_PLUGINS)
    if listening:
        raise RackError(f"a sealed plugin starts a listener of its own: {', '.join(sorted(listening))}")
    dirs = [plugins_dir / name for name in SEALED_PLUGINS]
    missing = [str(d) for d in dirs if not (d / "bridge_plugin.py").is_file()]
    if missing:
        raise RackError(f"a sealed plugin is not in this checkout: {', '.join(missing)}")
    bodies = {
        # Shapes: bridge/tldrack/plugin_sources.py, profiles.py and features.py own them. `exact`
        # is the seal against the Settings page: no press there mounts a plugin this list left out.
        "plugins.json": {"version": 1, "exact": True, "plugins": [str(d.resolve()) for d in dirs]},
        "profiles.json": {"version": 1, "default": profiles[0]["id"], "profiles": [dict(p) for p in profiles]},
        "features.json": {"version": 1, "off": list(SEALED_FEATURES_OFF)},
    }
    written = {}
    for name, body in bodies.items():
        path = config / name
        path.write_text(json.dumps(body, indent=2) + "\n")
        written[name] = path
    return written


# -- who holds what ------------------------------------------------------------


def _accepts(port: int, timeout: float = 0.5) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(timeout)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def _listener_pid(port: int) -> int | None:
    """The pid listening on `port`, by `lsof`, or None (none, or no `lsof` to ask)."""
    try:
        found = subprocess.run(
            ["lsof", "-t", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN"], capture_output=True, text=True, timeout=5, check=False
        )
        return int(found.stdout.split()[0])
    except (OSError, subprocess.TimeoutExpired, IndexError, ValueError):
        return None


def _command_of(pid: int) -> str:
    try:
        return subprocess.run(
            ["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, timeout=5, check=False
        ).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _holder(pid: int | None) -> str:
    """Who `pid` is, for a person: its pid and command line, or that no pid could be named."""
    if pid is None:
        return "an unnamed process"
    return f"pid {pid} ({' '.join(_command_of(pid).split())[:80] or '?'})"


def ports_held(port: int, status_port: int) -> list[str]:
    """One line per port something listens on, found by connecting; `lsof` only names the holder."""
    return [f":{each} is held by {_holder(_listener_pid(each))}" for each in (port, status_port) if _accepts(each)]


def _parent_of(pid: int) -> int | None:
    try:
        out = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True, timeout=5, check=False)
        return int(out.stdout.strip())
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None


def descends_from(pid: int, ancestor: int, parent_of: Callable[[int], int | None] = _parent_of) -> bool:
    """Is `ancestor` on `pid`'s parent chain, `pid` itself included?"""
    seen = set()
    current: int | None = pid
    while current is not None and current > 1 and current not in seen:
        if current == ancestor:
            return True
        seen.add(current)
        current = parent_of(current)
    return False


# -- a rack --------------------------------------------------------------------


@dataclass
class Rack:
    """What `start` started, as `<root>/rack.json` records it: never the environment itself, which
    holds whatever the caller's held. `stop` rebuilds that from the root."""

    root: str
    port: int
    status_port: int
    tldrack: list[str] = field(default_factory=lambda: ["tldrack"])
    base_tmux_tmpdir: str | None = None
    isolated: bool = False

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.status_port}/"

    def env(self) -> dict[str, str]:
        base = isolated_base(Path(self.root), os.environ) if self.isolated else dict(os.environ)
        if self.base_tmux_tmpdir is not None:
            base["TMUX_TMPDIR"] = self.base_tmux_tmpdir
        return sealed_env(Path(self.root), self.port, self.status_port, base=base, fresh=False)

    def save(self) -> None:
        (Path(self.root) / RECORD_FILE).write_text(json.dumps(asdict(self), indent=2) + "\n")

    @classmethod
    def load(cls, root: Path) -> Rack:
        path = Path(root).resolve() / RECORD_FILE
        try:
            body = json.loads(path.read_text())
        except (OSError, ValueError) as exc:
            raise RackError(f"no sealed rack recorded at {path} ({exc})") from exc
        if not isinstance(body, dict):
            raise RackError(f"{path} is not a rack record")
        return cls(
            root=str(body["root"]),
            port=int(body["port"]),
            status_port=int(body["status_port"]),
            tldrack=[str(part) for part in body.get("tldrack") or ["tldrack"]],
            base_tmux_tmpdir=body.get("base_tmux_tmpdir"),
            isolated=body.get("isolated") is True,
        )


def _tmux(env: Mapping[str, str], *args: str, socket_path: Path | None = None) -> subprocess.CompletedProcess[str]:
    head = ["tmux", "-S", str(socket_path)] if socket_path is not None else ["tmux"]
    return subprocess.run([*head, *args], capture_output=True, text=True, env=dict(env), timeout=15, check=False)


def tmux_sessions(env: Mapping[str, str]) -> list[str]:
    """The sessions on the default tmux server `env` names; none when there is no server."""
    found = _tmux(env, "list-sessions", "-F", "#{session_name}")
    return sorted(found.stdout.split()) if found.returncode == 0 else []


def bridge_pane_pid(rack: Rack) -> int | None:
    """The pid of the pane the bridge runs in, on the sealed `-L` socket `up` made."""
    path = tmux_socket_dir(Path(rack.env()["TMUX_TMPDIR"])) / bridge_socket(rack.status_port)
    if not path.exists():
        return None
    found = _tmux(rack.env(), "list-panes", "-a", "-F", "#{pane_pid}", socket_path=path)
    try:
        return int(found.stdout.split()[0])
    except (IndexError, ValueError):
        return None


def foreign_ports(rack: Rack) -> dict[int, str]:
    """Each of the rack's ports something listens on that does not descend from this rack's own
    bridge pane, with a line naming the holder. A listener `lsof` cannot name is foreign: what cannot
    be proven the rack's own is never treated as its own. Empty: every held port is the rack's."""
    pane = bridge_pane_pid(rack)
    foreign = {}
    for port in (rack.port, rack.status_port):
        if not _accepts(port):
            continue
        pid = _listener_pid(port)
        if pane is None or pid is None or not descends_from(pid, pane):
            foreign[port] = f":{port} is held by {_holder(pid)}, outside this rack's bridge pane"
    return foreign


def not_own(rack: Rack) -> list[str]:
    """One line per port of the rack its own bridge does not hold: free, or held by another process
    (`foreign_ports`). Empty: both ports are this rack's."""
    foreign = foreign_ports(rack)
    return [
        foreign.get(port) or f":{port} answers nothing"
        for port in (rack.port, rack.status_port)
        if port in foreign or not _accepts(port)
    ]


def require_own(rack: Rack) -> None:
    """Refuse a rack whose bridge is not its own: the one ownership proof every caller makes
    (module docstring § WHY START PROVES THE BRIDGE IS ITS OWN)."""
    lines = not_own(rack)
    if lines:
        raise RackError("another rack holds the dev ports, not the one started here: " + "; ".join(lines))


# -- the start lock ----------------------------------------------------------------


def lock_dir() -> Path:
    """The system temp directory the start lock lives in: `/tmp` where there is one, never under a
    home directory (module docstring § WHY TWO STARTS CANNOT INTERLEAVE)."""
    found = Path("/tmp" if os.path.isdir("/tmp") else tempfile.gettempdir()).resolve()
    home = Path.home().resolve()
    if found == home or home in found.parents:
        raise RackError(f"the temp directory {found} is under the home directory: the start lock is never put there")
    return found


def start_lock_path(port: int, status_port: int) -> Path:
    """The start lock of one port pair: one file per pair, so racks on other ports never wait."""
    return lock_dir() / f"tldrack-dev-rack-{port}-{status_port}.lock"


def _open_lock(path: Path) -> int:
    """Open the lock file, made 0600 here when missing; refuse a link, or a file not this user's."""
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        raise RackError(f"cannot open the start lock {path} ({exc}): another user's rack may hold these ports") from exc
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        os.close(fd)
        raise RackError(f"the start lock {path} is not a file of this user's: it is never used or removed here")
    os.fchmod(fd, 0o600)
    return fd


def lock_holder(path: Path) -> str:
    """Who the lock file says holds it, for a person: what its holder wrote on taking it."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return "a holder that left no record"
    with os.fdopen(fd) as held:
        body = held.read(4096)
    try:
        record = json.loads(body)
        return f"pid {record['pid']} ({_command_of(int(record['pid']))[:80] or 'gone'}), root {record['root']}, since {record['since']}"
    except (ValueError, KeyError, TypeError):
        return "a holder that left no record"


@contextmanager
def start_lock(
    port: int,
    status_port: int,
    root: Path,
    *,
    wait: float = START_LOCK_WAIT_SECONDS,
    say: Callable[[str], None] = print,
) -> Iterator[Path]:
    """Hold the port pair's start lock for the body, waiting at most `wait` seconds for it; refuse,
    naming the holder, when it does not come. Never breaks it. Why: module docstring § WHY TWO
    STARTS CANNOT INTERLEAVE."""
    path = start_lock_path(port, status_port)
    fd = _open_lock(path)
    try:
        deadline = time.monotonic() + wait
        tries = 0
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise RackError(
                        f"another sealed rack is starting on :{port}/:{status_port} ({lock_holder(path)}), and its start "
                        f"held the lock past {wait:.0f} s: wait for it to finish, then look again; {path} is never broken"
                    ) from None
                tries += 1
                if tries == 2:  # one poll in: a holder writes its record just after taking the lock
                    say(f"dev-rack: another start holds :{port}/:{status_port} ({lock_holder(path)}): waiting up to {wait:.0f} s")
                time.sleep(LOCK_POLL_SECONDS)
        since = datetime.now(timezone.utc).isoformat(timespec="seconds")
        os.ftruncate(fd, 0)
        os.pwrite(fd, json.dumps({"pid": os.getpid(), "root": str(root), "since": since}).encode(), 0)
        try:
            yield path
        finally:
            os.ftruncate(fd, 0)
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def start(
    root: Path,
    port: int = DEV_PORT,
    status_port: int = DEV_STATUS_PORT,
    *,
    tldrack: Sequence[str] = ("tldrack",),
    base: Mapping[str, str] | None = None,
    timeout: float = 90.0,
    lock_wait: float = START_LOCK_WAIT_SECONDS,
    seal: Seal = Seal(),
    say: Callable[[str], None] = print,
) -> Rack:
    """Start a sealed rack at `root` with `tldrack up`, record it, and prove its bridge is its own.
    Refuses while anything listens on either port, and while another `start` on the same ports is
    between its port check and its proof (`start_lock`); a start that fails stops what it may have
    started, and only that."""
    refuse_live_ports(port, status_port)
    root = Path(root).resolve()
    if seal.start_dir is not None and not (seal.start_dir.is_dir() and is_inside(seal.start_dir, root)):
        raise RackError(f"the start directory {seal.start_dir} is not a directory under the root {root}")
    if seal.isolated and base is not None:
        raise RackError("an isolated rack builds its own environment: it takes no base")
    with start_lock(port, status_port, root, wait=lock_wait, say=say):
        held = ports_held(port, status_port)
        if held:
            raise RackError("a dev port is taken, and a sealed rack never adopts or stops it: " + "; ".join(held))
        return _start_up(root, port, status_port, tldrack=tldrack, base=base, timeout=timeout, seal=seal, say=say)


def _start_up(
    root: Path,
    port: int,
    status_port: int,
    *,
    tldrack: Sequence[str],
    base: Mapping[str, str] | None,
    timeout: float,
    seal: Seal,
    say: Callable[[str], None],
) -> Rack:
    """`start`'s body under the start lock, once the ports were found free."""
    if seal.isolated:
        base = isolated_base(root, os.environ)
        Path(base["HOME"]).mkdir(parents=True, exist_ok=True, mode=0o700)
    env = sealed_env(root, port, status_port, base=base)
    write_config(root, seal.plugins_dir, profiles=seal.profiles)
    # A selftest's outer TMUX_TMPDIR is part of its base, not of the seal: it is recorded so `stop`
    # rebuilds the very environment `up` ran in, even with the seal broken on purpose.
    outer = base.get("TMUX_TMPDIR") if base is not None else None
    rack = Rack(str(root), port, status_port, list(tldrack), outer, seal.isolated)
    rack.save()  # before the start: a start that dies half-way still leaves `stop` its record
    _bridge_up(rack, env, start_dir=seal.start_dir or root, timeout=timeout, say=say)
    return rack


def _bridge_up(rack: Rack, env: Mapping[str, str], *, start_dir: Path, timeout: float, say: Callable[[str], None]) -> None:
    """`tldrack up` for a recorded rack, and the proof that the bridge is its own. A failure stops the rack."""
    argv = [
        *rack.tldrack,
        "up",
        "--port",
        str(rack.port),
        "--status-port",
        str(rack.status_port),
        "--no-open",
        "--no-build",
        "--start-dir",
        str(start_dir),
        "--timeout",
        str(timeout),
    ]
    say(f"dev-rack: {shlex.join(argv)}  (root {rack.root})")
    try:
        ran = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=timeout + 30, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        stop(rack, say=say)
        raise RackError(f"could not run {argv[0]}: {exc}") from exc
    if ran.returncode != 0:
        tail = "\n".join((ran.stderr or ran.stdout).strip().splitlines()[-6:])
        stop(rack, say=say)
        raise RackError(f"tldrack up failed ({ran.returncode}):\n{tail}")
    try:
        require_own(rack)
    except RackError:
        stop(rack, say=say)
        raise
    say(f"dev-rack: up at {rack.url}")


def _bridge_kill(rack: Rack, env: Mapping[str, str], say: Callable[[str], None]) -> None:
    """`tldrack kill` for a rack whose ports were proven its own."""
    argv = [*rack.tldrack, "kill", "--port", str(rack.port), "--status-port", str(rack.status_port)]
    say(f"dev-rack: {shlex.join(argv)}")
    with suppress(OSError, subprocess.TimeoutExpired):
        subprocess.run(argv, env=env, capture_output=True, text=True, timeout=60, check=False)


def _wait_ports_free(rack: Rack, foreign: Sequence[int] = (), seconds: float = PORT_FREE_SECONDS) -> list[str]:
    """Wait for the rack's own ports to free; a `foreign` one is not this stop's to free, so it is
    never waited on. Returns every port still held."""
    deadline = time.monotonic() + seconds
    while True:
        waiting = [port for port in (rack.port, rack.status_port) if port not in foreign and _accepts(port)]
        if not waiting or time.monotonic() >= deadline:
            return ports_held(rack.port, rack.status_port)
        time.sleep(0.25)


def stop(rack: Rack, *, say: Callable[[str], None] = print) -> list[str]:
    """Stop the rack `start` recorded and only that; returns what still holds a port (empty: stopped)."""
    env = rack.env()
    foreign = foreign_ports(rack)
    if foreign:
        # `tldrack kill` stops whatever ttyd holds the port it names: never while another holds one.
        say("dev-rack: not this rack's, left alone: " + "; ".join(foreign.values()))
    elif _accepts(rack.status_port):
        _bridge_kill(rack, env, say)
    sockets = tmux_socket_dir(Path(env["TMUX_TMPDIR"]))
    for path in sorted(sockets.iterdir()) if sockets.is_dir() else []:
        # Only a socket inside the sealed directory: by construction this rack's own server.
        if path.is_socket() and path.resolve().parent == sockets.resolve():
            _tmux(env, "kill-server", socket_path=path)
            say(f"dev-rack: tmux kill-server on {path.name}")
    held = _wait_ports_free(rack, list(foreign))
    say("dev-rack: stopped" if not held else "dev-rack: still held: " + "; ".join(held))
    return held


def again(rack: Rack, *, timeout: float = 90.0, say: Callable[[str], None] = print) -> None:
    """Stop the bridge of a recorded rack and start it in the same root. Refuses, before it stops anything, a rack whose
    bridge is not its own, and an isolated one: where that started is not in the record."""
    if rack.isolated:
        raise RackError("an isolated rack is not started again")
    env = rack.env()
    with start_lock(rack.port, rack.status_port, Path(rack.root), say=say):
        require_own(rack)  # inside the lock: the ports can change hands while this waits for it
        _bridge_kill(rack, env, say)
        held = _wait_ports_free(rack)
        if held:
            raise RackError("the bridge did not stop: " + "; ".join(held))
        _bridge_up(rack, env, start_dir=Path(rack.root), timeout=timeout, say=say)


def snapshot(rack: Rack, timeout: float = 10.0) -> dict:
    with urllib.request.urlopen(f"http://127.0.0.1:{rack.status_port}/snapshot", timeout=timeout) as resp:
        body = json.loads(resp.read())
    if not isinstance(body, dict):
        raise RackError("/snapshot did not answer an object")
    return body


def snapshot_sessions(rack: Rack) -> list[str]:
    rows = snapshot(rack).get("sessions") or []
    return sorted(str(row.get("session")) for row in rows if isinstance(row, dict) and row.get("session"))


def spawn_shell(rack: Rack, name: str) -> int:
    """`POST /spawn` a session of the sealed shell profile; returns the status code."""
    body = json.dumps({"name": name, "profile": SHELL_PROFILE["id"]}).encode()
    request = urllib.request.Request(
        f"http://127.0.0.1:{rack.status_port}/spawn", data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


def status(rack: Rack) -> dict[str, object]:
    """What a recorded rack holds right now, read only."""
    up = _accepts(rack.status_port)
    out: dict[str, object] = {
        "root": rack.root,
        "url": rack.url,
        "ports_held": ports_held(rack.port, rack.status_port),
        "ours": not not_own(rack),
        "tmux_sessions": tmux_sessions(rack.env()),
    }
    if up:
        with suppress(OSError, ValueError, RackError):
            out["snapshot_sessions"] = snapshot_sessions(rack)
    return out


# -- selftest --------------------------------------------------------------------


def _short_root(prefix: str) -> Path:
    """A fresh directory short enough for a tmux socket path: under /tmp where there is one."""
    parent = "/tmp" if os.path.isdir("/tmp") else None
    return Path(tempfile.mkdtemp(prefix=prefix, dir=parent)).resolve()


@contextmanager
def outer_server() -> Iterator[dict[str, str]]:
    """A throwaway `TMUX_TMPDIR` standing in for the default server, with one decoy session in it."""
    outer = _short_root("dev-rack-outer-")
    env = {key: value for key, value in os.environ.items() if key not in SHED_NAMES}
    env["TMUX_TMPDIR"] = str(outer)
    made = _tmux(env, "new-session", "-d", "-s", DECOY_SESSION)
    if made.returncode != 0:
        raise RackError(f"could not make the decoy session: {made.stderr.strip()}")
    try:
        yield env
    finally:
        sockets = tmux_socket_dir(outer)
        for path in sorted(sockets.iterdir()) if sockets.is_dir() else []:
            if path.is_socket():
                _tmux(env, "kill-server", socket_path=path)
        shutil.rmtree(outer, ignore_errors=True)


def default_server_sessions() -> list[str]:
    """The sessions on the REAL default tmux server, read only: the operator's rack."""
    env = {key: value for key, value in os.environ.items() if key not in (*SHED_NAMES, "TMUX_TMPDIR")}
    return tmux_sessions(env)


def selftest(*, tldrack: Sequence[str] = ("tldrack",), port: int = DEV_PORT, status_port: int = DEV_STATUS_PORT) -> int:
    """Prove the seal for real. Every check runs and prints ✓ or ✗; exit 1 when any failed."""
    failures: list[str] = []

    def check(ok: bool, what: str, detail: object = "") -> None:
        print(f"  {'✓' if ok else '✗'} {what}" + ("" if ok or detail == "" else f": {detail}"))
        if not ok:
            failures.append(what)

    held = ports_held(port, status_port)
    if held:
        print("dev-rack selftest: a dev port is taken, so nothing was started: " + "; ".join(held))
        return 1
    ours = (DECOY_SESSION, PROBE_SESSION)
    before = [name for name in default_server_sessions() if name in ours]
    root = _short_root("dev-rack-")
    rack: Rack | None = None
    with outer_server() as outer_env:
        try:
            check(tmux_sessions(outer_env) == [DECOY_SESSION], "the outer server holds the decoy", tmux_sessions(outer_env))
            rack = start(root, port, status_port, tldrack=tldrack, base=outer_env)
            sessions = snapshot_sessions(rack)
            check(sessions == [], "/snapshot lists zero sessions", sessions)
            code = spawn_shell(rack, PROBE_SESSION)
            check(code == 201, "POST /spawn of a shell session answers 201", code)
            sealed = tmux_sessions(rack.env())
            check(PROBE_SESSION in sealed, "the probe session is on the sealed server", sealed)
            outer = tmux_sessions(outer_env)
            check(outer == [DECOY_SESSION], "the outer server still lists only the decoy", outer)
        except RackError as exc:
            check(False, "the sealed rack started", exc)
        finally:
            left = stop(rack) if rack is not None else ports_held(port, status_port)
        check(left == [], "both dev ports are free after stop", left)
        check(_tmux(outer_env, "has-session", "-t", f"={DECOY_SESSION}").returncode == 0, "the decoy is alive after stop")
    after = [name for name in default_server_sessions() if name in ours]
    check(after == before, "the real default tmux server gained no dev-rack session", after)
    if failures:
        print(f"dev-rack selftest: FAILED ({len(failures)}): {failures[0]} — the root is kept at {root}")
        return 1
    shutil.rmtree(root, ignore_errors=True)
    print("dev-rack selftest: the seal holds")
    return 0


# -- the CLI ---------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="A sealed dev rack: start, report on and stop one bridge that shares nothing with the live one.",
        epilog=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    verbs = parser.add_subparsers(dest="verb", required=True)

    def rack_args(verb: argparse.ArgumentParser, *, needs_root: bool) -> None:
        verb.add_argument("--root", type=Path, required=needs_root, help="the rack's root directory")
        if not needs_root:
            verb.add_argument("--port", type=int, default=DEV_PORT)
            verb.add_argument("--status-port", type=int, default=DEV_STATUS_PORT)
            verb.add_argument(
                "--tldrack",
                default="tldrack",
                help='the CLI to run, split like a shell line (e.g. "uv run --project bridge tldrack")',
            )

    rack_args(verbs.add_parser("start", help="start a sealed rack and print its root"), needs_root=False)
    rack_args(verbs.add_parser("status", help="what a recorded rack holds now"), needs_root=True)
    rack_args(
        verbs.add_parser("again", help="stop a recorded rack's bridge and start it, with its sessions kept"), needs_root=True
    )
    rack_args(verbs.add_parser("stop", help="stop a recorded rack"), needs_root=True)
    run = verbs.add_parser("run", help="start, run a command inside the seal, stop")
    rack_args(run, needs_root=False)
    run.add_argument("--keep", action="store_true", help="keep the root after a clean run")
    run.add_argument("command", nargs=argparse.REMAINDER, help="-- the command")
    test = verbs.add_parser("selftest", help="prove the seal on this machine")
    test.add_argument("--port", type=int, default=DEV_PORT)
    test.add_argument("--status-port", type=int, default=DEV_STATUS_PORT)
    test.add_argument("--tldrack", default="tldrack")
    args = parser.parse_args(argv)
    made: Path | None = None

    try:
        if args.verb == "selftest":
            return selftest(tldrack=shlex.split(args.tldrack), port=args.port, status_port=args.status_port)
        if args.verb in ("status", "again", "stop"):
            rack = Rack.load(args.root)
            if args.verb == "again":
                again(rack)
                return 0
            if args.verb == "status":
                print(json.dumps(status(rack), indent=2))
                return 0
            return 0 if not stop(rack) else 1
        command = list(getattr(args, "command", []))
        command = command[1:] if command[:1] == ["--"] else command
        if args.verb == "run" and not command:
            parser.error("run needs a command after --")
        made = _short_root("dev-rack-") if args.root is None else None
        root = made or args.root
        if args.verb == "start":
            rack = start(root, args.port, args.status_port, tldrack=shlex.split(args.tldrack))
            print(rack.root)
            return 0
        rack = start(root, args.port, args.status_port, tldrack=shlex.split(args.tldrack))
        code = 1
        try:
            code = subprocess.run(command, env=rack.env(), check=False).returncode
        finally:
            left = stop(rack)
        if made and not args.keep and code == 0 and not left:
            shutil.rmtree(root, ignore_errors=True)
        elif made:
            print(f"dev-rack: the root is kept at {root}")
        return code if not left else max(code, 1)
    except RackError as exc:
        print(f"dev-rack: {exc}", file=sys.stderr)
        if made is not None and not (made / RECORD_FILE).exists():
            shutil.rmtree(made, ignore_errors=True)  # a refusal before the start leaves no root behind
        return 1


if __name__ == "__main__":
    sys.exit(main())
