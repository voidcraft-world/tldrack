"""`tldrack repo`: the harbor's planner from the shell.

The triage, the CLEANUP plan and the walk live in TypeScript, in the modules the rack's harbor
draws from, so there is one answer to "is this branch safe to delete?". This command does not
re-implement any of it: it finds `node` and the checkout's `ui/scripts/repo-cli.ts` and hands over
the terminal. That script owns the commands, their output and their exit codes; every argument
after `repo` reaches it untouched, `--help` included.

The one thing added here is where the bridge is: `TLDRACK_STATUS_URL`, built from the status
port (`--status-port`, else `TLDRACK_STATUS_PORT`, else `TLDRACK_PORT` + 1, else 7682:
`statusline.py` `resolve_port`), so a dev bridge is `tldrack repo --status-port 7791 status`.

Every builder here is pure apart from the filesystem and `node --version`, so the tests spawn
nothing; the command itself `exec`s node, so stdio, signals and the exit code are node's own.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import click

from tldrack.statusline import resolve_port
from tldrack.ui_static import checkout_ui_dir

#: The oldest node that runs the script: type stripping on by default and `module.registerHooks`.
#: `ui/package.json` `engines.node` says the same; `tests/test_repo_cli.py` holds the two equal.
MIN_NODE = (22, 18)
SCRIPT = Path("scripts") / "repo-cli.ts"
#: The loader the ui's tests use: Vite's `?raw` / `?url` and the sibling `@tldrack/schemas` link.
REGISTER = Path("tests") / "register.mjs"
#: Node 26 warns that `localStorage` is experimental the moment a browser module checks for it
#: (`local-network-gate.ts`); in a terminal that line reads as an error, and nothing here uses it.
QUIET = "--disable-warning=ExperimentalWarning"
STATUS_URL_ENV = "TLDRACK_STATUS_URL"
NODE_VERSION_TIMEOUT_SECONDS = 10
_VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)")


class RepoCliError(click.ClickException):
    """A refusal before node runs: exit 2, the script's own code for "nothing to talk to"."""

    exit_code = 2


def parse_node_version(text: str) -> tuple[int, int, int] | None:
    """`v22.18.0` → `(22, 18, 0)`; anything else is None."""
    match = _VERSION.match(text.strip())
    return (int(match[1]), int(match[2]), int(match[3])) if match else None


def node_version(node: str) -> str:
    try:
        result = subprocess.run(
            [node, "--version"], capture_output=True, text=True, timeout=NODE_VERSION_TIMEOUT_SECONDS, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout if result.returncode == 0 else ""


def find_node(which: Callable[[str], str | None] = shutil.which, version_of: Callable[[str], str] = node_version) -> str:
    """`node` on PATH at `MIN_NODE` or newer, else exit 2 with one sentence."""
    wanted = ".".join(map(str, MIN_NODE))
    node = which("node")
    if node is None:
        raise RepoCliError(f"node not found on PATH: tldrack repo needs Node.js {wanted} or newer.")
    raw = version_of(node)
    version = parse_node_version(raw)
    if version is None:
        raise RepoCliError(f"{node} did not say its version: tldrack repo needs Node.js {wanted} or newer.")
    if version[:2] < MIN_NODE:
        found = ".".join(map(str, version))
        raise RepoCliError(f"node {found} is too old: tldrack repo needs Node.js {wanted} or newer.")
    return node


def find_script(ui_dir: Path | None = None) -> Path:
    """`ui/scripts/repo-cli.ts` in the checkout this package was installed from (the place
    `ui_static.py` looks for `ui/dist`), with the loader and the installed dependencies it
    imports, else exit 2 with one sentence."""
    ui = checkout_ui_dir() if ui_dir is None else ui_dir
    script = ui / SCRIPT
    if not script.is_file() or not (ui / REGISTER).is_file():
        raise RepoCliError(f"no {SCRIPT} under {ui}: tldrack repo runs from a checkout (uv tool install --editable ./bridge).")
    if not (ui / "node_modules").is_dir():
        raise RepoCliError(f"{ui} has no node_modules: run `npm ci` there, then try again.")
    return script


def repo_argv(node: str, script: Path, args: Sequence[str]) -> list[str]:
    """`node --disable-warning=ExperimentalWarning --import <ui>/tests/register.mjs <script> <args…>`."""
    ui = script.parent.parent
    return [node, QUIET, "--import", str(ui / REGISTER), str(script), *args]


def status_url(status_port: int) -> str:
    return f"http://127.0.0.1:{status_port}"


def repo_env(env: Mapping[str, str], status_port: int) -> dict[str, str]:
    """The caller's environment with `TLDRACK_STATUS_URL` pointing at the status port."""
    return {**env, STATUS_URL_ENV: status_url(status_port)}


def required_node_range(ui_dir: Path) -> str | None:
    """`engines.node` of `ui/package.json`, for the test that holds `MIN_NODE` to it."""
    try:
        engines = json.loads((ui_dir / "package.json").read_text(encoding="utf-8")).get("engines")
    except (OSError, ValueError, AttributeError):
        return None
    value = engines.get("node") if isinstance(engines, dict) else None
    return value if isinstance(value, str) else None


def exec_node(argv: list[str], env: dict[str, str]) -> int:
    """Become node: its stdio, its signals, its exit code. Returns only when exec fails."""
    try:
        os.execve(argv[0], argv, env)
    except OSError as error:
        raise RepoCliError(f"could not run {argv[0]}: {error.strerror or error}.") from error
    return 2  # unreachable: execve either replaces this process or raises


#: The seam the tests replace: `(argv, env) -> exit code`.
run_node: Callable[[list[str], dict[str, str]], int] = exec_node


@click.command(
    "repo",
    add_help_option=False,
    context_settings={"ignore_unknown_options": True, "allow_interspersed_args": True},
)
@click.option(
    "--status-port",
    type=int,
    default=None,
    help="Status listener port (env TLDRACK_STATUS_PORT). [default: TLDRACK_PORT + 1, else 7682]",
)
@click.argument("args", nargs=-1, type=click.UNPROCESSED)
def repo(status_port: int | None, args: tuple[str, ...]) -> None:
    """The harbor from the shell: status, key, fetch, plan, cleanup, absorbed, restore (--help)."""
    port = status_port if status_port is not None else resolve_port([], dict(os.environ))
    script = find_script()
    node = find_node()
    raise SystemExit(run_node(repo_argv(node, script, args), repo_env(os.environ, port)))
