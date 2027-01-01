"""`tldrack doctor`: what this machine has, what is missing, and the one line that fixes each.

A stranger's first run fails for a small set of reasons: no tmux, no ttyd, no agent CLI, hooks
never installed, a port already held, a `paths.json` or `settings.json` with a typo. Each is a
`Check` here with a level and, when it is not ok, the fix. `doctor` changes nothing.

LEVELS. `FAIL` stops the rack from starting (tmux, ttyd, zsh, a bad configuration file). `WARN` leaves
it running with a part missing (no agent CLI, hooks not installed, the page not built). `OFF` is an
optional part the operator has not turned on, which is the default and not a problem: it is
listed so "is the namer on?" has one place to look. `OK` needs no words.

The checks are pure functions of a `Facts` value; `main.py` `doctor_facts` is the only part that
reads the machine, so every line `doctor` can print is testable without one.

TWO READERS. `tldrack doctor` prints `Check.line()`. The rack's Settings page reads the same
sections as JSON (`wire`, served at `GET /doctor` and printed by `doctor --json`), so the page and
the terminal can never disagree about what is missing. A check the page can fix with one request
names it in `action`: a closed set of kinds, each a route that already exists and already guards
itself. The page offers a button for a kind it knows and prints `fix` for the rest.

INSTALL HINTS fit the system doctor runs on (`INSTALLS`, the one table of them): a hint that tells a
Linux machine to `brew install` is a second problem on the screen that names the first. macOS gets
brew's line; any other system gets its package manager's, with apt's spelling as the example and no
claim that every Linux is Debian.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Callable
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tldrack.profiles import resolve_cli
from tldrack.rack_script import MIN_NODE_MAJOR, node_supported
from tldrack.review_clients import clients_path
from tldrack.review_prove import Installed

OK, WARN, FAIL, OFF = "ok", "warn", "fail", "off"
MARK = {OK: "✓", WARN: "!", FAIL: "✗", OFF: "·"}


@dataclass(frozen=True)
class Install:
    """How one tool is installed: brew's formula on macOS, the package's name for a Linux package
    manager (None when distributions do not carry it), and the project's page, kept where one exists."""

    brew: str
    package: str | None
    link: str = ""

    def hint(self, system: str) -> str:
        """The one line that installs it on `system` (a `sys.platform` value)."""
        if system == "darwin":
            line = f"brew install {self.brew}"
        elif self.package is not None:
            line = f"install {self.package} with your package manager (Debian, Ubuntu: sudo apt-get install -y {self.package})"
        else:
            return f"install it: {self.link}"
        return f"{line}, or {self.link}" if self.link else line


#: Every tool doctor can ask for, and how to install it. The one owner of install hints.
INSTALLS = {
    "tmux": Install("tmux", "tmux"),
    "ttyd": Install("ttyd", "ttyd", "https://github.com/tsl0922/ttyd"),
    "zsh": Install("zsh", "zsh"),
    "node": Install("node", "nodejs", "https://nodejs.org"),
    "uv": Install("uv", None, "https://docs.astral.sh/uv/"),
}
#: Tools the bridge cannot start without, and what a missing one says. zsh: every pane starts
#: through it (`profiles.py`), and macOS ships it while most Linux images do not.
REQUIRED_TOOLS = {
    "tmux": "not found",
    "ttyd": "not found",
    "zsh": "not found: the bridge starts every pane through zsh, so no pane can start",
}
#: Tools a part of the rack needs: the page's build, and running from a checkout.
OPTIONAL_TOOLS = {
    "node": "to build the page (ui/dist)",
    "uv": "to run from a checkout",
}
#: An agent CLI is what a session runs. One is enough.
AGENT_CLIS = ("claude", "codex")
#: `action.kind`: `POST /profiles/install-hooks {"profile": action.profile}`.
ACTION_INSTALL_HOOKS = "install-hooks"


@dataclass(frozen=True)
class Check:
    name: str
    level: str
    detail: str = ""
    fix: str = ""
    #: What a page may offer to do about it (`ACTION_*`), or None. The terminal prints `fix`.
    action: Mapping[str, str] | None = None

    def line(self) -> str:
        text = f" {MARK[self.level]} {self.name:<24} {self.detail}".rstrip()
        return f"{text}\n     → {self.fix}" if self.fix and self.level != OK else text

    def wire(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "level": self.level,
            "detail": self.detail,
            "fix": self.fix if self.level != OK else "",
            "action": dict(self.action) if self.action is not None and self.level != OK else None,
        }


@dataclass
class Facts:
    """Everything `doctor` reads from the machine, gathered once (`gather`)."""

    tools: Mapping[str, str | None]
    #: `paths.describe()`: roles and stores, or `{"error": …}`.
    paths: Mapping[str, Any]
    #: The optional parts and whether each is on, or the settings file's error text.
    settings: Mapping[str, bool] | str
    #: `(profile id, kind, cli found, hooks installed or None when it has none to install)`.
    profiles: list[tuple[str, str, bool, bool | None]] = field(default_factory=list)
    #: port → `(pid, command)` of its listener, or None when free.
    ports: Mapping[int, tuple[int, str] | None] = field(default_factory=dict)
    status_port: int = 7682
    #: The running bridge's `/snapshot`, or None when it does not answer.
    snapshot: Mapping[str, Any] | None = None
    ui_dist: Path | None = None
    #: The packages behind the checkout's lock, in words (locked_deps.py); None when there is no checkout to ask.
    packages_behind: tuple[str, ...] | None = None
    #: Whether phone pushes have a topic (notify.json), and the suggester's stored mode.
    notify_on: bool = False
    next_step_mode: str = "off"
    #: Where the plugin list comes from (`plugin_sources.PluginSource.describe`), None when unknown.
    plugin_source: str | None = None
    #: The plugin names settings.json `plugins` gives an object to.
    plugin_settings: tuple[str, ...] = ()
    #: The feature switches that are off (features.py), and why its file could not be read, if so.
    features_off: tuple[str, ...] = ()
    features_error: str | None = None
    #: What a page added (features.py `on_keys`): a plugin mounted, a gated plugin told to run, a
    #: default-off loop started.
    features_on: tuple[str, ...] = ()
    #: The main checkouts the worktree plugin serves (its `GET /repos`), or None when no plugin answers.
    worktree_repos: tuple[str, ...] | None = None
    #: The system the install hints are written for (`sys.platform`): constant for the process, so a
    #: default and not a gathered fact.
    system: str = sys.platform
    #: What `node --version` printed, or None when there is no node or it did not answer.
    node_version: str | None = None
    #: Whether the script runner is on for this rack: its switch, `features.py` `script_runner`, off until switched on.
    script_runner_on: bool = False
    #: Whether adversarial review is on (`features.py` `adversarial_review`), and its login as `review_login.py`
    #: `login_state` reads it: `none`, `ready`, or why it is refused. None when it was not read.
    reviews_on: bool = False
    #: Whether each new pull request gets a review with no press: `features.py` `auto_reviews`, with both switches it needs on.
    auto_reviews_on: bool = False
    review_login: str | None = None
    #: The Claude client reviews would start (`review_prove.py` `installed_client`). None when it was not asked or found.
    review_client: Installed | None = None
    #: Whether LEAD lessons are on (`features.py` `lead_lessons`).
    lessons_on: bool = False


def served_worktree_repos(payload: object) -> tuple[str, ...] | None:
    """The worktree plugin's `GET /repos` body as absolute main-checkout paths, or None for anything else."""
    repos = payload.get("repos") if isinstance(payload, Mapping) else None
    if not isinstance(repos, list):
        return None
    paths = (repo.get("path") for repo in repos if isinstance(repo, Mapping))
    return tuple(os.path.normpath(os.path.expanduser(path)) for path in paths if isinstance(path, str) and path)


def worktree_repos_check(snapshot: Mapping[str, Any] | None, served: tuple[str, ...] | None) -> Check | None:
    """A live session works in a worktree of a repository the worktree plugin does not serve: the rack
    draws its island from git's own files (work_trees.py), but has no PR, CLEAN or harbor for it until
    the operator lists the repository. None when there is nothing to say (no bridge, no plugin)."""
    if snapshot is None or served is None:
        return None
    sessions = snapshot.get("sessions")
    mains: set[str] = set()
    for row in sessions if isinstance(sessions, list) else ():
        tree = row.get("work_tree") if isinstance(row, Mapping) and row.get("live") else None
        main = tree.get("main") if isinstance(tree, Mapping) else None
        if isinstance(main, str) and main:
            mains.add(os.path.normpath(main))
    unlisted = sorted(mains - set(served))
    if not unlisted:
        return Check("worktree repos", OK, f"{len(served)} served" + (f", {len(mains)} in use" if mains else ""))
    entries = ", ".join(f'"{main}"' for main in unlisted)
    return Check(
        "worktree repos",
        WARN,
        f"agents work in worktrees of {', '.join(unlisted)}, which the worktree plugin does not serve:"
        " islands only, no PR / CLEAN",
        f"add {entries} to settings.json plugins.worktree.repos, then restart the bridge",
    )


def tool_checks(tools: Mapping[str, str | None], system: str = sys.platform) -> list[Check]:
    checks = []
    for name, missing in REQUIRED_TOOLS.items():
        found = tools.get(name)
        checks.append(Check(name, OK, found) if found else Check(name, FAIL, missing, INSTALLS[name].hint(system)))
    for name, purpose in OPTIONAL_TOOLS.items():
        found = tools.get(name)
        fix = f"{INSTALLS[name].hint(system)}, {purpose}"
        checks.append(Check(name, OK, found) if found else Check(name, WARN, "not found", fix))
    agents = [name for name in AGENT_CLIS if tools.get(name)]
    checks.append(
        Check("agent CLI", OK, ", ".join(agents))
        if agents
        else Check(
            "agent CLI", WARN, "none found", f"install one of: {', '.join(AGENT_CLIS)}. Sessions still open, as plain shells"
        )
    )
    return checks


def path_checks(described: Mapping[str, Any]) -> list[Check]:
    if "error" in described:
        return [Check("paths", FAIL, str(described["error"]), "fix or remove paths.json")]
    checks = [Check(role, OK, f"{described[role]['dir']}  ({described[role]['source']})") for role in ("config", "state", "data")]
    mapped = {name: entry for name, entry in described.get("stores", {}).items() if entry["source"] != "data"}
    checks += [Check(f"store {name}", OK, f"{entry['dir']}  (paths.json)") for name, entry in sorted(mapped.items())]
    return checks


def hook_checks(profiles: list[tuple[str, str, bool, bool | None]]) -> list[Check]:
    checks = []
    for profile_id, kind, cli, hooks in profiles:
        if hooks is None:
            continue  # a plain shell has no hooks
        name = f"hooks {profile_id}"
        if not cli:
            checks.append(Check(name, OFF, f"the {kind} CLI is not installed"))
        elif hooks:
            checks.append(Check(name, OK, "installed"))
        else:
            checks.append(
                Check(
                    name,
                    WARN,
                    "not installed: its rows stay 'unknown'",
                    "tldrack hooks --install",
                    {"kind": ACTION_INSTALL_HOOKS, "profile": profile_id},
                )
            )
    return checks


def port_checks(ports: Mapping[int, tuple[int, str] | None], status_port: int, snapshot: Mapping[str, Any] | None) -> list[Check]:
    checks = []
    for port, holder in sorted(ports.items()):
        name = f"port {port}"
        if holder is None:
            checks.append(Check(name, OK, "free"))
            continue
        pid, command = holder
        ours = "tldrack" in command or "ttyd" in command
        if port == status_port and snapshot is None:
            checks.append(
                Check(
                    name,
                    FAIL,
                    f"held by pid {pid}, and /snapshot does not answer",
                    f"if that is a wedged bridge: tldrack kill && tldrack up; else quit pid {pid}",
                )
            )
        elif ours:
            checks.append(Check(name, OK, f"this rack (pid {pid})"))
        else:
            checks.append(
                Check(
                    name,
                    FAIL,
                    f"held by another program (pid {pid}: {command[:60]})",
                    "quit it, or run the rack elsewhere: tldrack up --port <n> --status-port <n>",
                )
            )
    return checks


def optional_checks(facts: Facts) -> list[Check]:
    if isinstance(facts.settings, str):
        return [Check("settings", FAIL, facts.settings, "fix or remove settings.json")]
    parts = dict(facts.settings)
    parts["next step"] = facts.next_step_mode != "off"
    parts["phone pushes"] = facts.notify_on
    how = {
        "session namer": 'settings.json "session_namer": true',
        "next step": "tldrack next-step --mode shadow",
        "phone pushes": "tldrack notify --init",
        "live marks": 'settings.json "lease_module"',
        "supervisor": 'settings.json "supervisor_url"',
        "extra origins": 'settings.json "allowed_origins"',
    }
    checks = [
        Check(name, OK if on else OFF, "on" if on else f"off  (turn on: {how.get(name, 'settings.json')})")
        for name, on in sorted(parts.items())
    ]
    checks.append(features_check(facts.features_off, facts.features_error))
    if facts.features_on:
        checks.append(features_on_check(facts.features_on))
    checks.append(plugins_check(facts))
    checks.append(
        plugin_settings_check(facts.plugin_settings, facts.snapshot.get("plugins") if facts.snapshot is not None else None)
    )
    if (repos := worktree_repos_check(facts.snapshot, facts.worktree_repos)) is not None:
        checks.append(repos)
    checks.append(script_runner_check(facts.script_runner_on, facts.node_version, facts.system))
    checks.append(review_check(facts.reviews_on, facts.review_login, auto=facts.auto_reviews_on))
    checks.append(lessons_check(facts.lessons_on))
    if facts.review_client is not None:
        checks.append(review_client_check(facts.reviews_on, facts.review_client))
    return checks


def review_check(on: bool, login: str | None, *, auto: bool = False) -> Check:
    """Adversarial review (review_service.py): the switch, and whether there is a login. A review needs both, and neither
    sends anything. What does is a press, or a new pull request with `auto` (auto_reviews.py)."""
    if not on:
        left = login not in (None, "none")
        kept = "; its login is still stored: `tldrack review logout` removes it" if left else ""
        return Check("adversarial review", OFF, f"off  (experimental{kept})")
    name = "adversarial review"
    if login == "ready":
        each = "each REVIEW press and each new pull request" if auto else "each REVIEW press"
        return Check(name, OK, f"on, with a login: {each} is one call on your Claude plan")
    if login not in (None, "none"):
        return Check(name, WARN, f"on, but its login file is refused: {login}", "tldrack review logout, then login again")
    return Check(name, WARN, "on, with no login: nothing can be sent", "claude setup-token, then tldrack review login")


def lessons_check(on: bool) -> Check:
    """LEAD lessons (lessons/service.py): a switch alone. A reflection is a session on one of the accounts the rack has."""
    if not on:
        return Check("LEAD lessons", OFF, "off  (experimental)")
    return Check("LEAD lessons", OK, "on: each REFLECT press starts one session, on an account of yours")


def review_client_check(on: bool, client: Installed) -> Check:
    """The Claude Code release a review would start. A release nobody proved is refused, which matters once reviews are on."""
    name = "review client"
    if client.proven:
        return Check(name, OK, f"Claude Code {client.version}, proven")
    if not client.version:
        return Check(name, WARN if on else OFF, "the installed Claude Code did not say its release inside the sandbox")
    if client.refused is not None:
        said = f"Claude Code {client.version}, not proven: {clients_path()} is refused: {client.refused}"
        return Check(name, WARN if on else OFF, said, "remove that file, then tldrack review prove")
    return Check(name, WARN if on else OFF, f"Claude Code {client.version}, not proven", "tldrack review prove")


def script_runner_check(on: bool, version: str | None, system: str = sys.platform) -> Check:
    """The experimental script runner (rack_script/) and the Node it runs scripts with. Off, a Node it
    could not use is a fact for later and no problem; on, it is a part missing."""
    if node_supported(version):
        return Check("script runner", OK if on else OFF, f"{'on' if on else 'off  (experimental)'}, node {version}")
    found = f"node {version} is too old" if version else "node not found"
    needs = f"needs node {MIN_NODE_MAJOR} or newer: {found}"
    if not on:
        return Check("script runner", OFF, f"off  (experimental; {needs})")
    return Check("script runner", WARN, needs, INSTALLS["node"].hint(system))


def features_check(off: tuple[str, ...], error: str | None) -> Check:
    """What the operator switched off on the Settings page (features.py). Off is a choice, so it
    is listed, never warned about; a file that cannot be read is the warning."""
    if error:
        return Check("switched off", WARN, error, "fix or remove features.json, or save any switch on the Settings page")
    if not off:
        return Check("switched off", OK, "nothing: every part runs")
    return Check("switched off", OFF, f"{', '.join(off)}  (change: the rack's Settings page)")


def features_on_check(on: tuple[str, ...]) -> Check:
    """What a page switched ON that a bridge with no stored switches would not run (features.py
    § What a page added). A choice like the off list, and listed for the same reason: a plugin that
    is mounted, or told to run, because a page said so is named where the operator reads."""
    return Check("switched on", OK, f"{', '.join(on)}: said on the rack's Settings page")


def plugins_check(facts: Facts) -> Check:
    """What the running bridge mounts, and where the list comes from (`plugin_sources.py`)."""
    source = f"  (from {facts.plugin_source})" if facts.plugin_source else ""
    if facts.snapshot is None:
        return Check("plugins", OFF, f"the bridge is not running: start it to see what it mounts{source}")
    mounted = facts.snapshot.get("plugins")
    names = sorted(mounted) if isinstance(mounted, Mapping) else []
    return Check("plugins", OK if names else OFF, (", ".join(names) or "none mounted") + source)


def plugin_settings_check(configured: tuple[str, ...], mounted: object) -> Check:
    """settings.json `plugins`: which plugins have an object, and, with the bridge up, any that
    names a plugin it did not mount (a typo, or a plugin that failed to load)."""
    if not configured:
        return Check("plugin settings", OFF, 'none: every plugin at its defaults  (set: settings.json "plugins")')
    names = ", ".join(sorted(configured))
    if not isinstance(mounted, Mapping):
        return Check("plugin settings", OK, names)
    stray = sorted(name for name in configured if name not in mounted)
    if stray:
        return Check(
            "plugin settings",
            WARN,
            f"{names}; not mounted: {', '.join(stray)}",
            "check the name against the plugins line, or why that plugin did not load (bridge log)",
        )
    return Check("plugin settings", OK, names)


def ui_check(ui_dist: Path | None) -> Check:
    if ui_dist is not None:
        return Check("page", OK, str(ui_dist))
    return Check(
        "page",
        WARN,
        "ui/dist is not built: / says so instead of showing the rack",
        "tldrack up builds it from a checkout (needs node and npm)",
    )


def package_checks(behind: tuple[str, ...] | None) -> list[Check]:
    if behind is None:
        return []
    if not behind:
        return [Check("packages", OK, "as bridge/uv.lock pins them, or later")]
    fix = "RESTART BRIDGE or UPDATE on the Settings page installs them (needs uv)"
    return [Check("packages", WARN, f"behind the checkout: {'; '.join(behind)}", fix)]


def run_checks(facts: Facts) -> list[tuple[str, list[Check]]]:
    """Every section and its checks, in the order `doctor` prints them. Pure."""
    bridge = (
        Check("bridge", OK, f"up on :{facts.status_port}")
        if facts.snapshot is not None
        else Check("bridge", OFF, f"not running on :{facts.status_port}  (start: tldrack up)")
    )
    return [
        ("tools", [*tool_checks(facts.tools, facts.system), *package_checks(facts.packages_behind)]),
        ("directories", path_checks(facts.paths)),
        ("ports", [*port_checks(facts.ports, facts.status_port, facts.snapshot), bridge]),
        ("hooks", hook_checks(facts.profiles)),
        ("page", [ui_check(facts.ui_dist)]),
        ("optional parts", optional_checks(facts)),
    ]


def verdict(sections: list[tuple[str, list[Check]]]) -> tuple[int, str]:
    """`(exit code, closing line)`: 1 only when something stops the rack from starting."""
    levels = [check.level for _, checks in sections for check in checks]
    failed, warned = levels.count(FAIL), levels.count(WARN)
    if failed:
        return 1, f"{failed} problem{'s' if failed != 1 else ''} to fix before the rack starts"
    if warned:
        return 0, f"ready, with {warned} part{'s' if warned != 1 else ''} missing"
    return 0, "ready"


def wire(sections: list[tuple[str, list[Check]]]) -> dict[str, Any]:
    """The sections as JSON, with the verdict: what `GET /doctor` answers and `doctor --json` prints."""
    code, closing = verdict(sections)
    return {
        "sections": [{"title": title, "checks": [check.wire() for check in checks]} for title, checks in sections],
        "exit": code,
        "verdict": closing,
    }


def missing_required(
    names: tuple[str, ...] = tuple(REQUIRED_TOOLS), which: Callable[[str], str | None] | None = None, system: str = sys.platform
) -> list[Check]:
    """The failing checks of the required tools in `names`, exactly as `doctor` prints them: what
    `tldrack up` and the server's own start refuse with, so no second copy of a hint exists."""
    tools = find_tools(which)
    return [check for check in tool_checks(tools, system) if check.level == FAIL and check.name in names]


def find_tools(which: Callable[[str], str | None] | None = None) -> dict[str, str | None]:
    """Where each tool is, or None. zsh is the shell the bridge starts panes with, asked of the
    function that resolves it for the bridge (`profiles.resolve_cli`), never a copy of its rule.
    `which` defaults to `shutil.which` as it is at call time."""
    which = which or shutil.which
    found = {name: which(name) for name in (*REQUIRED_TOOLS, *OPTIONAL_TOOLS, *AGENT_CLIS, "npm") if name != "zsh"}
    return {**found, "zsh": resolve_cli("shell", Path.home(), which)}
