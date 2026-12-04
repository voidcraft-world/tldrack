"""The first-run smoke: run what README.md § Quickstart tells a new user to run, and say which line failed.

    python3 scripts/first_run.py                      # the whole run, in a sealed root it removes after a pass
    python3 scripts/first_run.py --root DIR           # the same, in DIR, which is kept (CI reads the log there)
    python3 scripts/first_run.py --install-line linux # print the README's package-manager line for a system
    python3 scripts/first_run.py --install-line linux --tools tmux,ttyd,zsh,uv   # only those tools' part of it

THE README IS THE TEST. `quickstart_commands` reads the fenced blocks under `## Quickstart` from README.md
itself, and `plan` sorts every line it finds: a line this file does not know is an error that names it, so
a README edit that adds a step changes this test, and one that breaks a step fails it. The package-manager
lines are the README's too: `install.yml` runs what `--install-line` prints, so the line a reader copies
is the line CI ran. That makes README.md the one owner of the macOS and the Linux install lines; anything
else that installs the rack's tools (a weekly run on a Linux host) runs `--install-line` as well.

A SUBSET OF THE LINE (`--tools`, `install_table`). A job that gets some tools elsewhere (Node from
`actions/setup-node`) asks for the rest: `install_table` reads the README's line into its `&&` parts, each
naming the tools it installs, and both the full line and a subset are rendered from that one table, so a
tool added to the README reaches both. The table must render the README's line back to the character, a
part it cannot read is an error naming it, and a tool the line does not install is refused.

WHAT IS RUN, AND WHAT IS NOT (`plan`). Kept: the editable install of `bridge/` and `tldrack up`, the
latter from a fresh project directory, as the README's `cd` line asks. Dropped, each with its reason:
the package-manager line (the workflow, or the machine, already ran it), the clone (this checkout is the
clone), and the two lines that install and log in an agent CLI (no account ever reaches a runner, and
`doctor` reads a missing agent CLI as a warning, not a failure: `bridge/tldrack/doctor.py` `verdict`).

THE CHECKS (`run`), in order, each stopping the run with the line it was on:

1. the install line exits 0, and `uv tool list` in the sealed tool directory names `tldrack` at the
   tree's version (`bridge/pyproject.toml`). There is no `tldrack --version` to ask;
2. `tldrack doctor` exits 0;
3. `tldrack up --no-open` exits 0, and it built the page: `ui/dist/index.html` was absent and is there;
4. `GET /` on the status port is 200 and is that built page, byte for byte, not `ui_static`'s not-built
   answer;
5. `GET /snapshot` is 200 and lists no session;
6. `tldrack kill` with both ports named exits 0, and then both ports are free.

THE SEAL. Everything runs in `dev_rack.sealed_env(root)` with `dev_rack.write_config(root)`: its own
directories, its own tmux server, no plugin that binds a port of its own, a shell profile only. The seal
is written once, there (`scripts/dev_rack.py` owns it — see the note there). The ports are the ones the
README gives for occupied ports (7781 and 7791), read from the README, never the live rack's.

Two more things are this run's alone. `UV_TOOL_DIR` and `UV_TOOL_BIN_DIR` sit under the root, and that
bin directory leads the PATH: without them the install line REPLACES the operator's installed `tldrack`
with one that points at this checkout. So `uv tool list`, read with the caller's own environment, is
taken first and last, and a difference fails the run. And `ui/dist` must not exist yet, because a first
run is the run that builds it; this script never deletes a build, since the live rack serves one.

Whatever happens, the rack this run started is stopped (`dev_rack.stop`, which stops only a listener
that descends from this root's own bridge). Stdlib only, like `dev_rack.py`.
"""

from __future__ import annotations

import argparse
import io
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dev_rack  # noqa: E402 — a sibling script, not a package

ROOT = dev_rack.ROOT
README = ROOT / "README.md"
HEADING = "## Quickstart"

#: The README's line for occupied ports, which gives the ports a second rack uses.
PORTS_RE = re.compile(r"TLDRACK_PORT=(\d+)\s+TLDRACK_STATUS_PORT=(\d+)")
FENCE_RE = re.compile(r"^```(\w*)\s*$")
#: A trailing comment: `#` after whitespace, so a `#` inside a URL is kept.
COMMENT_RE = re.compile(r"\s+#\s.*$")

#: The package manager a line's first word names, and the system it is the README's line for.
PACKAGE_MANAGERS = {"brew": "macos", "apt-get": "linux", "apt": "linux"}
#: The systems `--install-line` answers for, by `platform.system()`.
SYSTEMS = {"Darwin": "macos", "Linux": "linux"}
#: The agent CLIs a Quickstart line may install or log in to; no account reaches a runner.
AGENT_CLIS = ("claude", "codex")
AGENT_INSTALL_RE = re.compile(r"claude\.ai/install\.sh|@anthropic-ai/claude-code|@openai/codex")
BRIDGE_ARG_RE = re.compile(r"(^|/)bridge/?$")
#: The tool a package installs, where the two names differ; every other package is the tool it names.
PACKAGE_TOOLS = {"nodejs": "node", "npm": "node"}
#: A part of an install line that fetches one tool's own installer (`curl … | sh`), by the URL it fetches.
INSTALLERS = {"uv": re.compile(r"//astral\.sh/uv/install\.sh\b")}
#: How the parts of an install line are joined, which a README line uses exactly so.
AND = " && "

NOT_BUILT_MARK = "the page is not built"  # ui_static.py `NOT_BUILT`'s heading
BUILDING_MARK = "building the page"  # what `tldrack up` says while it builds (main.py `build_ui_if_missing`)
UP_TIMEOUT = 480.0  # a first `up` runs `npm ci` and the page's build before the bridge starts
STEP_TIMEOUT = 300.0


class FirstRunError(RuntimeError):
    """The README cannot be read as a Quickstart, or a line of it failed: the message names which."""


# -- reading the README ---------------------------------------------------------


def quickstart_section(readme_text: str) -> str:
    """The text under `## Quickstart` (a heading that starts so), up to the next `## ` heading."""
    lines = readme_text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith(HEADING)), None)
    if start is None:
        raise FirstRunError(f"README.md has no `{HEADING}` heading: the first-run smoke reads its commands there")
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return "\n".join(lines[start + 1 : end])


def quickstart_commands(readme_text: str) -> list[str]:
    """Each command of the fenced shell blocks under `## Quickstart`, in order: trailing comments
    dropped, `\\` continuations joined."""
    commands: list[str] = []
    fence: str | None = None
    pending = ""
    for raw in quickstart_section(readme_text).splitlines():
        marker = FENCE_RE.match(raw.strip())
        if marker:
            fence = None if fence is not None else marker.group(1)
            continue
        if fence is None or fence not in ("", "bash", "sh", "shell", "console"):
            continue
        line = COMMENT_RE.sub("", raw).strip()
        if not line or line.startswith("#"):
            continue
        if line.endswith("\\"):
            pending += line[:-1].strip() + " "
            continue
        commands.append(pending + line)
        pending = ""
    if not commands:
        raise FirstRunError(f"README.md's `{HEADING}` has no fenced shell block: nothing to run")
    return commands


def readme_ports(readme_text: str) -> tuple[int, int]:
    """The ttyd and status ports the README gives for occupied ports."""
    found = PORTS_RE.search(readme_text)
    if found is None:
        raise FirstRunError("README.md gives no `TLDRACK_PORT=… TLDRACK_STATUS_PORT=…` line for occupied ports")
    return int(found.group(1)), int(found.group(2))


# -- the plan ----------------------------------------------------------------------


@dataclass(frozen=True)
class Step:
    """One Quickstart line and what this run does with it. `kind` is one of `KINDS`."""

    line: str
    kind: str
    kept: bool
    why: str
    #: For a package-manager line: the system it installs for (`PACKAGE_MANAGERS`).
    system: str | None = None


KINDS = ("package-manager", "agent-install", "agent-login", "clone", "cd", "install", "up")


def _words(line: str) -> list[str]:
    try:
        return shlex.split(line)
    except ValueError as exc:
        raise FirstRunError(f"README Quickstart line `{line}` is not a shell line: {exc}") from exc


def classify(line: str) -> Step:
    """What this run does with one Quickstart line. A line it does not know is an error naming it."""
    words = _words(line)
    head = words[1] if words[:1] == ["sudo"] and len(words) > 1 else (words[0] if words else "")
    if head in PACKAGE_MANAGERS:
        why = "the machine's own tools: the workflow (or you) ran it before this script"
        return Step(line, "package-manager", False, why, PACKAGE_MANAGERS[head])
    if AGENT_INSTALL_RE.search(line):
        return Step(line, "agent-install", False, "an agent CLI: no account reaches a runner, and doctor only warns")
    if words[:1] and words[0] in AGENT_CLIS and words[1:] in ([], ["login"]):
        return Step(line, "agent-login", False, "an agent log-in: no account reaches a runner")
    if words[:2] == ["git", "clone"]:
        return Step(line, "clone", False, "this checkout is the clone")
    if words[:1] == ["cd"]:
        return Step(line, "cd", True, "`tldrack up` runs from a fresh project directory under the root")
    if words[:3] == ["uv", "tool", "install"] and any(BRIDGE_ARG_RE.search(word) for word in words[3:]):
        return Step(line, "install", True, "installs `tldrack` from this checkout's bridge/, into the root's own tool dir")
    if words[:2] == ["tldrack", "up"]:
        return Step(line, "up", True, "starts the rack, building the page the first time")
    raise FirstRunError(
        f"README Quickstart line `{line}` is one scripts/first_run.py does not know: "
        "teach `classify` what to do with it (run it, or drop it with a reason)"
    )


def plan(commands: Sequence[str]) -> list[Step]:
    """Every Quickstart command as a `Step`, kept or dropped with its reason. The plan must keep exactly
    one install line and one `tldrack up`, the install first."""
    steps = [classify(command) for command in commands]
    kept = [step.kind for step in steps if step.kept and step.kind != "cd"]
    if kept != ["install", "up"]:
        raise FirstRunError(
            f"README Quickstart runs {kept or 'nothing'}: a first run is one `uv tool install … bridge`, then one `tldrack up`"
        )
    return steps


def install_line(steps: Sequence[Step], system: str, tools: Sequence[str] | None = None) -> str:
    """The README's package-manager line for `system` (`macos` or `linux`), or only the part of it that
    installs `tools`: both rendered from its `install_table`."""
    found = [step.line for step in steps if step.kind == "package-manager" and step.system == system]
    if len(found) != 1:
        raise FirstRunError(f"README Quickstart has {len(found)} package-manager lines for {system}, not one")
    return render_install(install_table(found[0]), tools)


@dataclass(frozen=True)
class Part:
    """One `&&` part of an install line. `kind` is `prep` (readies its package manager, kept while a part
    installing through that manager is), `packages` (installs `packages` through `manager`) or
    `installer` (runs the installer of `tool`)."""

    text: str
    kind: str
    manager: str | None = None
    packages: tuple[str, ...] = ()
    tool: str | None = None

    def tools(self) -> list[str]:
        """The tools this part installs, in the line's order."""
        if self.kind == "installer":
            return [str(self.tool)]
        return list(dict.fromkeys(PACKAGE_TOOLS.get(package, package) for package in self.packages))


def read_part(text: str) -> Part:
    """What one `&&` part of a package-manager line installs. A part it does not know is an error naming it."""
    words = _words(text)
    command = words[1:] if words[:1] == ["sudo"] else words
    if command[:1] and command[0] in PACKAGE_MANAGERS:
        if "install" not in command:
            return Part(text, "prep", manager=command[0])
        packages = tuple(word for word in command[command.index("install") + 1 :] if not word.startswith("-"))
        if not packages:
            raise FirstRunError(f"README install part `{text}` installs no package")
        return Part(text, "packages", manager=command[0], packages=packages)
    tool = next((tool for tool, url in INSTALLERS.items() if url.search(text)), None)
    if tool is not None:
        return Part(text, "installer", tool=tool)
    raise FirstRunError(
        f"README install part `{text}` is one scripts/first_run.py does not know: "
        "teach `read_part` (`INSTALLERS`) which tool it installs"
    )


def install_table(line: str) -> list[Part]:
    """The README's package-manager line as its parts. Rendered whole it is the line, to the character."""
    parts = [read_part(text) for text in line.split(AND)]
    if render_install(parts) != line:
        raise FirstRunError(f"README install line `{line}` does not read back as its `&&` parts")
    return parts


def render_install(parts: Sequence[Part], tools: Sequence[str] | None = None) -> str:
    """The install line for `tools` (None: every tool, which is the README's line itself). A part that
    installs packages keeps only the asked tools' packages; a `prep` part stays while a part of its
    manager does. A tool the line does not install is refused."""
    if tools is None:
        return AND.join(part.text for part in parts)
    known = list(dict.fromkeys(tool for part in parts for tool in part.tools()))
    unknown = [tool for tool in tools if tool not in known]
    if unknown or not tools:
        raise FirstRunError(f"the install line installs {', '.join(known)}; not {', '.join(unknown) or 'an empty list of tools'}")
    rendered: list[tuple[Part, str]] = []
    for part in parts:
        if part.kind == "installer" and part.tool in tools:
            rendered.append((part, part.text))
        elif part.kind == "packages":
            dropped = {package for package in part.packages if PACKAGE_TOOLS.get(package, package) not in tools}
            if len(dropped) < len(part.packages):
                rendered.append((part, shlex.join(word for word in _words(part.text) if word not in dropped)))
        elif part.kind == "prep":
            rendered.append((part, part.text))
    installing = {part.manager for part, _ in rendered if part.kind == "packages"}
    return AND.join(text for part, text in rendered if part.kind != "prep" or part.manager in installing)


def install_argv(step: Step, root: Path) -> list[str]:
    """The install line as argv, its `…/bridge` path pointed at this checkout's `bridge/`."""
    return [str(root / "bridge") if BRIDGE_ARG_RE.search(word) else word for word in _words(step.line)]


def up_argv(step: Step, tldrack: str) -> list[str]:
    """`tldrack up` as the README writes it, plus `--no-open`: a script never raises a browser tab."""
    words = _words(step.line)
    return [tldrack, *words[1:], *([] if "--no-open" in words else ["--no-open"])]


# -- the run -----------------------------------------------------------------------


def tree_version(root: Path = ROOT) -> str:
    """The one version the tree holds (CLAUDE.md § Durable rack facts): bridge/pyproject.toml's."""
    with (root / "bridge" / "pyproject.toml").open("rb") as handle:
        return str(tomllib.load(handle)["project"]["version"])


def run_env(sealed: Mapping[str, str], root: Path) -> dict[str, str]:
    """The sealed environment plus this run's own uv tool directories, their bin first on the PATH."""
    env = dict(sealed)
    env["UV_TOOL_DIR"] = str(root / "uv-tools")
    env["UV_TOOL_BIN_DIR"] = str(root / "uv-bin")
    env["PATH"] = os.pathsep.join([env["UV_TOOL_BIN_DIR"], env.get("PATH", "")])
    return env


def uv_tool_list(env: Mapping[str, str] | None = None) -> str:
    """`uv tool list` as `env` (default: the caller's own) sees it."""
    done = subprocess.run(["uv", "tool", "list"], capture_output=True, text=True, env=dict(env or os.environ), check=False)
    return done.stdout + done.stderr


def tool_report(env: Mapping[str, str]) -> list[str]:
    """Which tmux, ttyd, node, npm and uv this run found, and their versions: what the machine installed."""
    lines = []
    for tool, flag in (("tmux", "-V"), ("ttyd", "--version"), ("node", "--version"), ("npm", "--version"), ("uv", "--version")):
        path = shutil.which(tool, path=env.get("PATH"))
        if path is None:
            lines.append(f"  {tool:<5} not found")
            continue
        try:
            out = subprocess.run([path, flag], capture_output=True, text=True, timeout=15, check=False)
            version = (out.stdout or out.stderr).strip().splitlines()[0] if (out.stdout or out.stderr).strip() else "?"
        except (OSError, subprocess.TimeoutExpired):
            version = "?"
        lines.append(f"  {tool:<5} {version}  ({path})")
    return lines


def http_get(port: int, path: str, timeout: float = 15.0) -> tuple[int, bytes]:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except OSError as exc:
        raise FirstRunError(f"GET {path} on :{port} did not answer ({exc})") from exc


@dataclass
class Runner:
    """One first run's commands, each echoed and held to its exit code."""

    env: dict[str, str]
    say: Callable[[str], None]

    def __call__(self, line: str, argv: Sequence[str], cwd: Path, timeout: float = STEP_TIMEOUT, *, readme: bool = True) -> str:
        self.say(f"first-run: $ {shlex.join(argv)}" + (f"   (README: {line})" if readme else ""))
        try:
            done = subprocess.run(list(argv), cwd=cwd, env=self.env, capture_output=True, text=True, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise FirstRunError(f"`{line}` could not run: {exc}") from exc
        output = (done.stdout + done.stderr).rstrip()
        for text in output.splitlines()[-40:]:
            self.say(f"    {text}")
        if done.returncode != 0:
            raise FirstRunError(f"`{line}` exited {done.returncode}")
        return output


def run(steps: Sequence[Step], root: Path, *, readme_text: str, say: Callable[[str], None] = print) -> list[str]:
    """The first run, in a sealed root. Returns the check lines (each `✓ …`); raises `FirstRunError`
    naming the line that failed. Whatever happens, the rack it started is stopped."""
    port, status_port = readme_ports(readme_text)
    dist = ROOT / "ui" / "dist"
    if (dist / "index.html").exists():
        raise FirstRunError(
            f"{dist} exists, and a first run is the run that builds it: run this from a fresh clone, "
            "or remove that build if it is this checkout's own (never the live rack's)"
        )
    held = dev_rack.ports_held(port, status_port)
    if held:
        raise FirstRunError("a port the README gives is taken, and this run never adopts or stops it: " + "; ".join(held))
    root = Path(root).resolve()
    try:
        env = run_env(dev_rack.sealed_env(root, port, status_port), root)
        dev_rack.write_config(root)
    except dev_rack.RackError as exc:
        raise FirstRunError(f"the seal refused: {exc}") from exc
    project = root / "project"
    project.mkdir()
    tldrack = str(Path(env["UV_TOOL_BIN_DIR"]) / "tldrack")
    rack = dev_rack.Rack(str(root), port, status_port, [tldrack])
    rack.save()
    shell = Runner(env, say)
    checks: list[str] = []

    def check(what: str) -> None:
        checks.append(f"✓ {what}")
        say(f"first-run: ✓ {what}")

    say("first-run: the tools this machine installed:")
    for line in tool_report(env):
        say(line)
    cwd = ROOT
    try:
        for step in steps:
            if not step.kept:
                say(f"first-run: skip `{step.line}`: {step.why}")
            elif step.kind == "cd":
                cwd = project
                say(f"first-run: `{step.line}` → {project}")
            elif step.kind == "install":
                shell(step.line, install_argv(step, ROOT), cwd)
                version = tree_version()
                listed = uv_tool_list(env)
                if not re.search(rf"^tldrack v{re.escape(version)}\b", listed, re.MULTILINE):
                    raise FirstRunError(f"`{step.line}` left `uv tool list` without tldrack v{version}:\n{listed}")
                check(f"the install line exits 0, and tldrack is v{version}, the tree's version")
                shell("tldrack doctor", [tldrack, "doctor"], cwd, readme=False)
                check("tldrack doctor exits 0")
            elif step.kind == "up":
                output = shell(step.line, up_argv(step, tldrack), cwd, timeout=UP_TIMEOUT)
                if not (dist / "index.html").is_file() or BUILDING_MARK not in output:
                    raise FirstRunError(f"`{step.line}` exited 0 but did not build the page ({dist})")
                check(f"{step.line} exits 0, and it built the page")
                code, body = http_get(status_port, "/")
                if code != 200 or NOT_BUILT_MARK.encode() in body or body != (dist / "index.html").read_bytes():
                    raise FirstRunError(f"GET / on :{status_port} answered {code}, not the built page")
                check(f"GET / on :{status_port} is 200 and is the built page")
                snapshot = dev_rack.snapshot(rack)
                sessions = snapshot.get("sessions") or []
                if sessions:
                    raise FirstRunError(f"GET /snapshot lists {len(sessions)} session(s) on a first run, not none")
                check("GET /snapshot is 200 and lists no session")
                kill = ["kill", "--port", str(port), "--status-port", str(status_port)]
                shell(f"tldrack {shlex.join(kill)}", [tldrack, *kill], cwd, readme=False)
                left = dev_rack._wait_ports_free(rack)
                if left:
                    raise FirstRunError("after tldrack kill, a port is still held: " + "; ".join(left))
                check(f"tldrack kill frees :{port} and :{status_port}")
    except (dev_rack.RackError, OSError, ValueError) as exc:
        raise FirstRunError(str(exc)) from exc
    finally:
        left = dev_rack.stop(rack, say=say)
        if left:
            say("first-run: a port is still held after the stop: " + "; ".join(left))
    return checks


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run README.md § Quickstart in a sealed root and say which line failed.",
        epilog=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--root", type=Path, help="the run's root, kept afterwards (default: a fresh one, removed on a pass)")
    parser.add_argument(
        "--install-line",
        choices=sorted(set(SYSTEMS.values())),
        help="print the README's package-manager line for this system, and run nothing",
    )
    parser.add_argument(
        "--tools",
        type=lambda text: [tool.strip() for tool in text.split(",") if tool.strip()],
        help="with --install-line: only the part of that line that installs these tools (comma-separated)",
    )
    args = parser.parse_args(argv)
    if args.tools is not None and not args.install_line:
        parser.error("--tools reads a subset of --install-line's line: name the system too")
    # Line by line, so a log interleaves the report with the commands' own stderr in the order they ran.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(line_buffering=True)
    try:
        readme_text = README.read_text()
        steps = plan(quickstart_commands(readme_text))
        if args.install_line:
            print(install_line(steps, args.install_line, args.tools))
            return 0
    except FirstRunError as exc:
        print(f"first-run: {exc}", file=sys.stderr)
        return 1

    made = dev_rack._short_root("first-run-") if args.root is None else None
    root = made or args.root
    before = uv_tool_list()
    code = 0
    try:
        checks = run(steps, root, readme_text=readme_text)
    except FirstRunError as exc:
        print(f"first-run: ✗ {exc}", file=sys.stderr)
        # The log's name: owned by bridge/tldrack/ensure.py `bridge_log_name` — see the note there.
        log = Path(root) / "state" / f"bridge-{readme_ports(readme_text)[1]}.log"
        print(f"first-run: the root is kept at {root}; the bridge's log is {log}", file=sys.stderr)
        code = 1
    after = uv_tool_list()
    if after != before:
        print(f"first-run: ✗ `uv tool list` changed during the run:\nbefore:\n{before}\nafter:\n{after}", file=sys.stderr)
        code = 1
    if code == 0:
        print(f"first-run: the Quickstart works on {platform.system()} ({len(checks)} checks); `uv tool list` is unchanged")
        if made is not None:
            shutil.rmtree(made, ignore_errors=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
